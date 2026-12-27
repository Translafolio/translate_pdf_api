"""Runs in PostgreSQL, for the workers that execute them."""

from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

from psycopg2.extensions import cursor as Cursor
from psycopg2.extras import execute_values

from ....application.ports import (
    AnyClaim,
    Claim,
    ExtractionClaim,
    Recovered,
    RenderJob,
    RunClaim,
    RunLost,
)
from ....domain.run import (
    MAX_RUN_ATTEMPTS,
    EventDetails,
    ProviderDiagnostic,
    RunError,
    RunErrorCause,
    RunEventType,
    RunKind,
    RunStatus,
)
from ....domain.text_extraction import MAX_PAGE_TEXT_LENGTH, ExtractedPage
from ....domain.token_usage import TokenUsage
from .database import Database
from .extraction_rows import extraction_options_from_json, ocr_model_from_json
from .run_rows import (
    end_rendering,
    finish_run,
    insert_event,
    llm_from_json,
    options_from_json,
)
from .token_usage_rows import add_token_usage

# Runs taken from lost workers in one transaction. The next sweep finds the others.
_RECOVERY_BATCH = 100


class PostgresExecutionStore:
    """Claim runs, save their progress one attempt at a time, and recover lost ones."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def claim(self, run_id: UUID) -> AnyClaim | None:
        """Start an attempt of a queued run, or return None when it isn't queued.

        Messages may arrive twice, so one for a running run is ignored. If its worker
        is gone, recover() queues the run again.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.attempts, f.owner_id, r.file_id, r.options, r.llm_settings,
                       r.rendering, r.render_pages, r.result_cache_key,
                       r.kind, r.lost_workers
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE r.id = %s AND r.status = 'queued' FOR UPDATE OF r
                """,
                (run_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            attempts = int(row[0])
            cursor.execute(
                """
                UPDATE api.runs SET
                    status = 'running', attempts = attempts + 1,
                    heartbeat_at = CURRENT_TIMESTAMP,
                    started_at = COALESCE(started_at, CURRENT_TIMESTAMP)
                WHERE id = %s
                """,
                (run_id,),
            )
            render: RenderJob | None = None
            if row[5]:
                # Rendering keeps the steps that ran before, so it does not start over.
                render = RenderJob(
                    cache_key=None if row[7] is None else bytes(row[7]),
                    pages=None if row[6] is None else tuple(row[6]),
                )
            else:
                insert_event(
                    cursor,
                    run_id,
                    EventDetails(
                        RunEventType.RUN_RETRIED
                        if row[9]
                        else RunEventType.RUN_STARTED
                    ),
                )
            if RunKind(row[8]) is RunKind.TEXT_EXTRACTION:
                return ExtractionClaim(
                    run_id=run_id,
                    attempt=attempts + 1,
                    user_id=row[1],
                    file_id=row[2],
                    options=extraction_options_from_json(row[3]),
                    ocr_model=ocr_model_from_json(row[4]),
                )
            return Claim(
                run_id=run_id,
                attempt=attempts + 1,
                user_id=row[1],
                file_id=row[2],
                options=options_from_json(row[3]),
                llm=llm_from_json(row[4]),
                render=render,
            )

    def heartbeat(self, claim: RunClaim) -> bool:
        """Note that the worker is alive, and tell whether the user asked to cancel."""
        with self._database.transaction() as cursor:
            cancel_requested = _lock(cursor, claim)
            cursor.execute(
                "UPDATE api.runs SET heartbeat_at = CURRENT_TIMESTAMP WHERE id = %s",
                (claim.run_id,),
            )
            return cancel_requested

    def release(self, claim: RunClaim) -> None:
        """Queue the run again, without counting its worker as lost."""
        with self._database.transaction() as cursor:
            if _lock(cursor, claim):
                finish_run(cursor, claim.run_id, RunStatus.CANCELED)
                return
            _requeue(cursor, claim.run_id)

    def recover(
        self, worker_lost_after: timedelta, resend_job_after: timedelta
    ) -> Recovered:
        """Queue or finish the runs of lost workers, and have lost jobs sent again."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT id, lost_workers, cancel_requested FROM api.runs
                WHERE status = 'running' AND heartbeat_at < CURRENT_TIMESTAMP - %s
                ORDER BY heartbeat_at LIMIT %s FOR UPDATE SKIP LOCKED
                """,
                (worker_lost_after, _RECOVERY_BATCH),
            )
            lost = cursor.fetchall()
            for run_id, lost_before, cancel_requested in lost:
                if cancel_requested:
                    finish_run(cursor, run_id, RunStatus.CANCELED)
                elif lost_before + 1 >= MAX_RUN_ATTEMPTS:
                    finish_run(cursor, run_id, RunStatus.FAILED, RunError.WORKER_LOST)
                else:
                    cursor.execute(
                        "UPDATE api.runs SET lost_workers = lost_workers + 1"
                        " WHERE id = %s",
                        (run_id,),
                    )
                    _requeue(cursor, run_id)
            # The outbox sends every event that is not marked as published.
            cursor.execute(
                """
                UPDATE api.run_events e SET published_at = NULL
                FROM api.runs r
                WHERE r.id = e.run_id AND r.status = 'queued'
                  AND e.type = 'run_queued'
                  AND e.published_at < CURRENT_TIMESTAMP - %s
                  AND e.sequence = (
                      SELECT MAX(last.sequence) FROM api.run_events last
                      WHERE last.run_id = r.id
                  )
                """,
                (resend_job_after,),
            )
            return Recovered(runs=len(lost), jobs=cursor.rowcount)

    def add_event(
        self, claim: RunClaim, event: EventDetails, usage: Sequence[TokenUsage] = ()
    ) -> bool:
        """Save an event and what was used, and tell whether the user asked to cancel."""
        with self._database.transaction() as cursor:
            if usage:
                # Usage refers to the account, and accounts are locked before runs.
                cursor.execute(
                    "SELECT 1 FROM api.users WHERE id = %s FOR KEY SHARE",
                    (claim.user_id,),
                )
            cancel_requested = _lock(cursor, claim)
            insert_event(cursor, claim.run_id, event)
            add_token_usage(cursor, claim.user_id, claim.run_id, usage)
            return cancel_requested

    def complete(
        self, claim: Claim, cache_key: bytes, sdk_run_id: int | None, *, cache_hit: bool
    ) -> None:
        """Finish a run and remember where its PDF is."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            cursor.execute(
                """
                UPDATE api.runs SET
                    status = 'completed', finished_at = CURRENT_TIMESTAMP,
                    result_cache_key = %s, sdk_run_id = %s, cache_hit = %s
                WHERE id = %s
                """,
                (cache_key, sdk_run_id, cache_hit, claim.run_id),
            )
            insert_event(
                cursor, claim.run_id, EventDetails(RunEventType.RUN_COMPLETED)
            )

    def complete_extraction(
        self,
        claim: ExtractionClaim,
        pages: Sequence[ExtractedPage],
        sdk_run_id: int,
        *,
        cache_hit: bool,
    ) -> None:
        """Keep the text of the pages, and finish the extraction."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            execute_values(
                cursor,
                "INSERT INTO api.extracted_pages (run_id, page, text) VALUES %s",
                [(claim.run_id, page.page, _storable(page.text)) for page in pages],
            )
            cursor.execute(
                """
                UPDATE api.runs SET
                    status = 'completed', finished_at = CURRENT_TIMESTAMP,
                    sdk_run_id = %s, cache_hit = %s
                WHERE id = %s
                """,
                (sdk_run_id, cache_hit, claim.run_id),
            )
            insert_event(
                cursor, claim.run_id, EventDetails(RunEventType.RUN_COMPLETED)
            )

    def load_render_input(self, claim: Claim) -> tuple[dict[UUID, str], bytes | None]:
        """Return the run's edits by block ID, and the PDF rendered with them before."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            cursor.execute(
                "SELECT block_id, translated_text FROM api.run_edits WHERE run_id = %s",
                (claim.run_id,),
            )
            edits = {row[0]: str(row[1]) for row in cursor.fetchall()}
            cursor.execute(
                "SELECT content FROM api.edited_results WHERE run_id = %s",
                (claim.run_id,),
            )
            row = cursor.fetchone()
            return edits, None if row is None else bytes(row[0])

    def complete_render(self, claim: Claim, content: bytes) -> None:
        """Keep the PDF rendered with the run's edits, and complete the run again."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            cursor.execute(
                """
                INSERT INTO api.edited_results (run_id, content) VALUES (%s, %s)
                ON CONFLICT (run_id) DO UPDATE
                    SET content = EXCLUDED.content, used_at = CURRENT_TIMESTAMP
                """,
                (claim.run_id, content),
            )
            end_rendering(cursor, claim.run_id)

    def fail(
        self,
        claim: RunClaim,
        error: RunError,
        cause: RunErrorCause | None = None,
        diagnostic: ProviderDiagnostic | None = None,
    ) -> None:
        """Finish a run that can't be completed, or a rendering, which keeps the result."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            finish_run(cursor, claim.run_id, RunStatus.FAILED, error, cause, diagnostic)

    def cancel(self, claim: RunClaim) -> None:
        """Finish a run that the user canceled, or a rendering, which keeps the result."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            finish_run(cursor, claim.run_id, RunStatus.CANCELED)


def _lock(cursor: Cursor, claim: RunClaim) -> bool:
    """Lock the run and return its cancel flag, or raise RunLost."""
    cursor.execute(
        """
        SELECT cancel_requested FROM api.runs
        WHERE id = %s AND attempts = %s AND status = 'running' FOR UPDATE
        """,
        (claim.run_id, claim.attempt),
    )
    row = cursor.fetchone()
    if row is None:
        raise RunLost
    return bool(row[0])


def _requeue(cursor: Cursor, run_id: UUID) -> None:
    """Queue a running run again. Its event also becomes the new job."""
    cursor.execute("UPDATE api.runs SET status = 'queued' WHERE id = %s", (run_id,))
    insert_event(cursor, run_id, EventDetails(RunEventType.RUN_QUEUED))


def _storable(text: str) -> str:
    """Leave out what a PDF's text can hold but PostgreSQL can't: NUL and surrogates.

    Text past the limit is cut off, as a small PDF can hold any amount of it.
    """
    clean = text.replace("\0", "").encode("utf-8", "ignore").decode("utf-8")
    return clean[:MAX_PAGE_TEXT_LENGTH]
