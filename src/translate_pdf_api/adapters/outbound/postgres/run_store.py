"""Translation runs in PostgreSQL, for the users who own them."""

from datetime import timedelta
from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....application.ports import EditableRun, FinishedResult
from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.file import StorageQuota
from ....domain.llm import LlmSettings
from ....domain.run import (
    EventDetails,
    Run,
    RunError,
    RunErrorCause,
    RunEvent,
    RunEventType,
    RunKind,
    RunOptions,
    RunStatus,
    step_progress,
)
from .database import Database
from .run_queue import (
    cancel_run,
    check_active_runs,
    last_events,
    list_run_ids,
    queue_run,
    run_events,
    run_status,
    take_turn,
)
from .run_rows import (
    insert_event,
    llm_from_json,
    llm_to_json,
    options_from_json,
    options_to_json,
)
from .storage_usage import storage_full, storage_usage
from .token_usage_rows import load_run_usage

_KIND = RunKind.TRANSLATION
_USE_INTERVAL = timedelta(days=1)


class PostgresRunStore:
    """Keep runs and events. A run belongs to the owner of its file."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def create_run(
        self,
        user_id: UUID,
        file_id: UUID,
        options: RunOptions,
        llm: LlmSettings,
        max_active: int,
    ) -> tuple[Run, bool]:
        """Queue a run, unless an unfinished one already does the same."""
        with self._database.transaction() as cursor:
            run_id, is_new = queue_run(
                cursor,
                user_id,
                file_id,
                _KIND,
                options_to_json(options),
                llm_to_json(llm),
                max_active,
            )
            return _get_run(cursor, user_id, run_id), is_new

    def get_run(self, user_id: UUID, run_id: UUID) -> Run:
        """Return one of the user's runs."""
        with self._database.transaction() as cursor:
            return _get_run(cursor, user_id, run_id)

    def list_runs(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[Run]:
        """Return the user's runs, newest first."""
        with self._database.transaction() as cursor:
            found = list_run_ids(cursor, user_id, _KIND, file_id, limit, before)
            return _load_runs(cursor, user_id, found)

    def latest_runs(self, user_id: UUID, file_ids: list[UUID]) -> dict[UUID, Run]:
        """Return the newest run of each of these files that has one, by file."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT DISTINCT ON (r.file_id) r.id
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.file_id = ANY(%s)
                  AND r.kind = 'translation'
                ORDER BY r.file_id, r.id DESC
                """,
                (user_id, file_ids),
            )
            runs = _load_runs(cursor, user_id, [row[0] for row in cursor.fetchall()])
        return {run.file_id: run for run in runs}

    def translated_pages(self, user_id: UUID, file_ids: list[UUID]) -> dict[UUID, int]:
        """Count the pages of each file that are in the result of a completed run.

        A page counts once, however many runs translated it. A run whose pages are
        rendered again keeps its result, so it counts too.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT f.id,
                       CASE WHEN bool_or(r.options -> 'pages' = 'null'::jsonb)
                            THEN c.page_count ELSE count(DISTINCT chosen.page) END
                FROM api.runs r
                JOIN api.files f ON f.id = r.file_id
                JOIN api.file_contents c ON c.sha256 = f.content_sha256
                LEFT JOIN LATERAL jsonb_array_elements(
                    CASE jsonb_typeof(r.options -> 'pages')
                        WHEN 'array' THEN r.options -> 'pages' ELSE '[]'::jsonb END
                ) AS chosen(page) ON TRUE
                WHERE f.owner_id = %s AND r.file_id = ANY(%s)
                  AND r.kind = 'translation'
                  AND (r.status = 'completed' OR r.rendering)
                GROUP BY f.id, c.page_count
                """,
                (user_id, file_ids),
            )
            return dict(cursor.fetchall())

    def request_cancel(self, user_id: UUID, run_id: UUID) -> Run:
        """Cancel a queued run, or ask for a running one to be stopped."""
        with self._database.transaction() as cursor:
            cancel_run(cursor, user_id, run_id, _KIND)
            return _get_run(cursor, user_id, run_id)

    def has_finished(self, user_id: UUID, run_id: UUID) -> bool:
        """Tell whether a run is over. Rendering its pages again reopens it."""
        with self._database.transaction() as cursor:
            return run_status(cursor, user_id, run_id, _KIND).is_final

    def list_events(
        self, user_id: UUID, run_id: UUID, after: int, limit: int
    ) -> list[RunEvent]:
        """Return the events that follow a sequence number."""
        with self._database.transaction() as cursor:
            return run_events(cursor, user_id, run_id, _KIND, after, limit)

    def get_result(self, user_id: UUID, run_id: UUID) -> FinishedResult:
        """Find the PDF of a completed run, or raise while it isn't one.

        While its pages are rendered again, the run keeps its previous result.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.status, r.rendering, f.name, r.options ->> 'target_language',
                       r.result_cache_key, e.content
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                    LEFT JOIN api.edited_results e ON e.run_id = r.id
                WHERE f.owner_id = %s AND r.id = %s AND r.kind = 'translation'
                """,
                (user_id, run_id),
            )
            row = cursor.fetchone()
            if row is not None and row[5] is not None:
                # Downloading counts as use, recorded at most once a day.
                cursor.execute(
                    """
                    UPDATE api.edited_results SET used_at = CURRENT_TIMESTAMP
                    WHERE run_id = %s AND used_at < CURRENT_TIMESTAMP - %s
                    """,
                    (run_id, _USE_INTERVAL),
                )
        if row is None:
            raise not_found()
        _require_result(RunStatus(row[0]), rendering=bool(row[1]))
        return FinishedResult(
            file_name=row[2],
            target_language=row[3],
            cache_key=None if row[4] is None else bytes(row[4]),
            edited=None if row[5] is None else bytes(row[5]),
        )

    def get_editable(self, user_id: UUID, run_id: UUID) -> EditableRun:
        """Find a completed run's machine translation, or raise without one."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.status, r.rendering, r.result_cache_key, r.options,
                       c.page_count
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                    JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %s AND r.id = %s AND r.kind = 'translation'
                """,
                (user_id, run_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise not_found()
        _require_result(RunStatus(row[0]), rendering=bool(row[1]))
        if row[2] is None:
            raise _result_unavailable()
        return EditableRun(
            cache_key=bytes(row[2]),
            pages=options_from_json(row[3]).pages,
            page_count=int(row[4]),
        )

    def request_render(
        self,
        user_id: UUID,
        run_id: UUID,
        pages: tuple[int, ...] | None,
        max_active: int,
        quota: StorageQuota,
    ) -> Run:
        """Queue the rendering of a completed run's pages, with the same job as a run.

        The run is queued again, and completed again when the rendering ends, however
        it ends. Its lost workers count anew, but its attempts go on, so that no worker
        of an earlier one can write to it.
        """
        with self._database.transaction() as cursor:
            take_turn(cursor, user_id)
            cursor.execute(
                """
                SELECT r.status, r.result_cache_key
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.id = %s AND r.kind = 'translation'
                FOR UPDATE OF r
                """,
                (user_id, run_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise not_found()
            status = RunStatus(row[0])
            if status in {RunStatus.QUEUED, RunStatus.RUNNING}:
                raise ApplicationError(
                    ProblemCode.RUN_ACTIVE, "The run is queued or running"
                )
            _require_result(status, rendering=False)
            if row[1] is None:
                raise _result_unavailable()
            check_active_runs(cursor, user_id, max_active)
            # The new PDF's size is not known yet. It may go over by one PDF.
            if quota.is_full(storage_usage(cursor, user_id)[1]):
                raise storage_full(quota)
            cursor.execute(
                """
                UPDATE api.runs SET
                    status = 'queued', rendering = TRUE, render_pages = %s,
                    lost_workers = 0, cancel_requested = FALSE, heartbeat_at = NULL,
                    finished_at = NULL
                WHERE id = %s
                """,
                (None if pages is None else list(pages), run_id),
            )
            insert_event(cursor, run_id, EventDetails(RunEventType.RUN_QUEUED))
            return _get_run(cursor, user_id, run_id)


def _require_result(status: RunStatus, *, rendering: bool) -> None:
    """Raise unless the run has completed, also while its pages are rendered again."""
    if status is not RunStatus.COMPLETED and not rendering:
        raise ApplicationError(ProblemCode.RESULT_NOT_READY, "The run has not completed")


def _result_unavailable() -> ApplicationError:
    return ApplicationError(
        ProblemCode.RESULT_UNAVAILABLE, "The translated PDF is gone; run the file again"
    )


def _get_run(cursor: Cursor, user_id: UUID, run_id: UUID) -> Run:
    runs = _load_runs(cursor, user_id, [run_id])
    if not runs:
        raise not_found()
    return runs[0]


def _load_runs(cursor: Cursor, user_id: UUID, run_ids: list[UUID]) -> list[Run]:
    """Load the user's runs and the progress of their steps, newest first."""
    by_step, cache_hits = last_events(cursor, run_ids)
    token_usage = load_run_usage(cursor, user_id, run_ids)
    cursor.execute(
        """
        SELECT r.id, r.file_id, r.status, r.options, r.llm_settings, r.cache_hit,
               r.error_code, r.created_at, r.started_at, r.finished_at, r.rendering,
               r.error_cause
        FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = ANY(%s) AND r.kind = 'translation'
        ORDER BY r.id DESC
        """,
        (user_id, run_ids),
    )
    return [
        Run(
            id=row[0],
            file_id=row[1],
            status=RunStatus(row[2]),
            rendering=bool(row[10]),
            options=options_from_json(row[3]),
            llm=llm_from_json(row[4]),
            steps=step_progress(
                RunStatus(row[2]), by_step[row[0]], cache_hits.get(row[0])
            ),
            cache_hit=row[5],
            error=None if row[6] is None else RunError(row[6]),
            error_cause=None if row[11] is None else RunErrorCause(row[11]),
            created_at=row[7],
            started_at=row[8],
            finished_at=row[9],
            token_usage=token_usage.get(row[0], ()),
        )
        for row in cursor.fetchall()
    ]
