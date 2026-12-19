"""Runs in PostgreSQL, for the users who own them."""

from collections import defaultdict
from uuid import UUID, uuid7

from psycopg2.extensions import cursor as Cursor
from psycopg2.extras import Json

from ....application.ports import FinishedResult
from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.llm import LlmSettings
from ....domain.run import (
    EventDetails,
    Run,
    RunError,
    RunEvent,
    RunEventType,
    RunOptions,
    RunStatus,
    RunStepName,
    step_progress,
)
from .database import Database
from .run_rows import (
    event_from_row,
    insert_event,
    llm_from_json,
    llm_to_json,
    options_from_json,
    options_to_json,
)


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
        run_id = uuid7()
        stored_options = Json(options_to_json(options))
        stored_llm = Json(llm_to_json(llm))
        with self._database.transaction() as cursor:
            # Requests of one user take turns, so two can't queue the same run, the
            # limit can't be outrun and the file can't be deleted meanwhile.
            cursor.execute(
                "SELECT 1 FROM api.users WHERE id = %s FOR UPDATE", (user_id,)
            )
            cursor.execute(
                "SELECT 1 FROM api.files WHERE owner_id = %s AND id = %s",
                (user_id, file_id),
            )
            if cursor.fetchone() is None:
                raise not_found()
            if not options.no_cache:
                cursor.execute(
                    """
                    SELECT id FROM api.runs
                    WHERE file_id = %s AND status IN ('queued', 'running')
                        AND NOT cancel_requested
                        AND options = %s AND llm_settings = %s
                    ORDER BY id LIMIT 1
                    """,
                    (file_id, stored_options, stored_llm),
                )
                existing = cursor.fetchone()
                if existing is not None:
                    return _get_run(cursor, user_id, existing[0]), False
            cursor.execute(
                """
                SELECT count(*) FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.status IN ('queued', 'running')
                """,
                (user_id,),
            )
            row = cursor.fetchone()
            if row is not None and row[0] >= max_active:
                raise ApplicationError(
                    ProblemCode.TOO_MANY_ACTIVE_RUNS,
                    f"You can have {max_active} unfinished runs at a time",
                )
            cursor.execute(
                """
                INSERT INTO api.runs (id, file_id, options, llm_settings)
                VALUES (%s, %s, %s, %s)
                """,
                (run_id, file_id, stored_options, stored_llm),
            )
            insert_event(cursor, run_id, EventDetails(RunEventType.RUN_QUEUED))
            return _get_run(cursor, user_id, run_id), True

    def get_run(self, user_id: UUID, run_id: UUID) -> Run:
        """Return one of the user's runs."""
        with self._database.transaction() as cursor:
            return _get_run(cursor, user_id, run_id)

    def list_runs(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[Run]:
        """Return the user's runs, newest first."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.id FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %(user)s
                  AND (%(file)s::uuid IS NULL OR r.file_id = %(file)s::uuid)
                  AND (%(before)s::uuid IS NULL OR r.id < %(before)s::uuid)
                ORDER BY r.id DESC LIMIT %(limit)s
                """,
                {"user": user_id, "file": file_id, "before": before, "limit": limit},
            )
            return _load_runs(cursor, user_id, [row[0] for row in cursor.fetchall()])

    def request_cancel(self, user_id: UUID, run_id: UUID) -> Run:
        """Cancel a queued run, or ask for a running one to be stopped."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.status FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.id = %s FOR UPDATE OF r
                """,
                (user_id, run_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise not_found()
            status = RunStatus(row[0])
            if status is RunStatus.QUEUED:
                cursor.execute(
                    """
                    UPDATE api.runs
                    SET status = 'canceled', finished_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                    """,
                    (run_id,),
                )
                insert_event(cursor, run_id, EventDetails(RunEventType.RUN_CANCELED))
            elif status is RunStatus.RUNNING:
                cursor.execute(
                    "UPDATE api.runs SET cancel_requested = TRUE WHERE id = %s",
                    (run_id,),
                )
            else:
                raise ApplicationError(
                    ProblemCode.RUN_FINISHED, "The run has already finished"
                )
            return _get_run(cursor, user_id, run_id)

    def list_events(
        self, user_id: UUID, run_id: UUID, after: int, limit: int
    ) -> list[RunEvent]:
        """Return the events that follow a sequence number."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT 1 FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.id = %s
                """,
                (user_id, run_id),
            )
            if cursor.fetchone() is None:
                raise not_found()
            cursor.execute(
                """
                SELECT sequence, created_at, type, step, page, completed_pages,
                       cached_pages, total_pages, error_code
                FROM api.run_events WHERE run_id = %s AND sequence > %s
                ORDER BY sequence LIMIT %s
                """,
                (run_id, after, limit),
            )
            return [
                RunEvent(run_id, row[0], event_from_row(row[2:]), row[1])
                for row in cursor.fetchall()
            ]

    def get_result(self, user_id: UUID, run_id: UUID) -> FinishedResult:
        """Find the PDF of a completed run, or raise while it isn't one."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.status, f.name, r.options ->> 'target_language',
                       r.result_cache_key
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.id = %s
                """,
                (user_id, run_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise not_found()
        if RunStatus(row[0]) is not RunStatus.COMPLETED:
            raise ApplicationError(
                ProblemCode.RESULT_NOT_READY, "The run has not completed"
            )
        return FinishedResult(row[1], row[2], None if row[3] is None else bytes(row[3]))


def _get_run(cursor: Cursor, user_id: UUID, run_id: UUID) -> Run:
    runs = _load_runs(cursor, user_id, [run_id])
    if not runs:
        raise not_found()
    return runs[0]


def _load_runs(cursor: Cursor, user_id: UUID, run_ids: list[UUID]) -> list[Run]:
    """Load the user's runs and the progress of their steps, newest first."""
    cursor.execute(
        """
        SELECT DISTINCT ON (e.run_id, e.step)
               e.run_id, e.type, e.step, e.page, e.completed_pages, e.cached_pages,
               e.total_pages, e.error_code
        FROM api.run_events e
        WHERE e.run_id = ANY(%s) AND (e.step IS NOT NULL OR e.type = 'cache_hit')
          -- Steps of an attempt that another one replaced don't count.
          AND e.sequence > (
              SELECT COALESCE(MAX(a.sequence), 0) FROM api.run_events a
              WHERE a.run_id = e.run_id AND a.type IN ('run_started', 'run_retried')
          )
        ORDER BY e.run_id, e.step, e.sequence DESC
        """,
        (run_ids,),
    )
    last_events: defaultdict[UUID, dict[RunStepName, EventDetails]] = defaultdict(dict)
    cache_hits: dict[UUID, EventDetails] = {}
    for row in cursor.fetchall():
        event = event_from_row(row[1:])
        if event.step is None:
            cache_hits[row[0]] = event
        else:
            last_events[row[0]][event.step] = event
    cursor.execute(
        """
        SELECT r.id, r.file_id, r.status, r.options, r.llm_settings, r.cache_hit,
               r.error_code, r.created_at, r.started_at, r.finished_at
        FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = ANY(%s) ORDER BY r.id DESC
        """,
        (user_id, run_ids),
    )
    return [
        Run(
            id=row[0],
            file_id=row[1],
            status=RunStatus(row[2]),
            options=options_from_json(row[3]),
            llm=llm_from_json(row[4]),
            steps=step_progress(
                RunStatus(row[2]), last_events[row[0]], cache_hits.get(row[0])
            ),
            cache_hit=row[5],
            error=None if row[6] is None else RunError(row[6]),
            created_at=row[7],
            started_at=row[8],
            finished_at=row[9],
        )
        for row in cursor.fetchall()
    ]
