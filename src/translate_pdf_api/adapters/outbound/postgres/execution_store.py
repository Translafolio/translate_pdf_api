"""Runs in PostgreSQL, for the workers that execute them."""

from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....application.ports import Claim, RunLost
from ....domain.run import (
    MAX_RUN_ATTEMPTS,
    EventDetails,
    RunError,
    RunEventType,
    RunStatus,
)
from .database import Database
from .run_rows import insert_event, llm_from_json, options_from_json


class PostgresExecutionStore:
    """Claim runs and save their progress, one attempt at a time."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def claim(self, run_id: UUID, *, redelivered: bool) -> Claim | None:
        """Start an attempt, or return None when there is nothing to do.

        A running run is taken over only when its message was redelivered, which
        means that the worker that had it is gone. Any other message for it is a
        duplicate.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.status, r.attempts, r.cancel_requested, f.owner_id, r.file_id,
                       r.options, r.llm_settings
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE r.id = %s FOR UPDATE OF r
                """,
                (run_id,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            status, attempts = RunStatus(row[0]), int(row[1])
            if status is not RunStatus.QUEUED and not (
                status is RunStatus.RUNNING and redelivered
            ):
                return None
            if row[2]:
                _finish(cursor, run_id, RunStatus.CANCELED)
                return None
            if attempts >= MAX_RUN_ATTEMPTS:
                _finish(cursor, run_id, RunStatus.FAILED, RunError.WORKER_LOST)
                return None
            cursor.execute(
                """
                UPDATE api.runs SET
                    status = 'running', attempts = attempts + 1,
                    started_at = COALESCE(started_at, CURRENT_TIMESTAMP)
                WHERE id = %s
                """,
                (run_id,),
            )
            insert_event(
                cursor,
                run_id,
                EventDetails(
                    RunEventType.RUN_RETRIED if attempts else RunEventType.RUN_STARTED
                ),
            )
            return Claim(
                run_id=run_id,
                attempt=attempts + 1,
                user_id=row[3],
                file_id=row[4],
                options=options_from_json(row[5]),
                llm=llm_from_json(row[6]),
            )

    def add_event(self, claim: Claim, event: EventDetails) -> bool:
        """Save an event and tell whether the user asked to cancel."""
        with self._database.transaction() as cursor:
            cancel_requested = _lock(cursor, claim)
            insert_event(cursor, claim.run_id, event)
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

    def fail(self, claim: Claim, error: RunError) -> None:
        """Finish a run that can't be completed."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            _finish(cursor, claim.run_id, RunStatus.FAILED, error)

    def cancel(self, claim: Claim) -> None:
        """Finish a run that the user canceled."""
        with self._database.transaction() as cursor:
            _lock(cursor, claim)
            _finish(cursor, claim.run_id, RunStatus.CANCELED)


def _lock(cursor: Cursor, claim: Claim) -> bool:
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


def _finish(
    cursor: Cursor, run_id: UUID, status: RunStatus, error: RunError | None = None
) -> None:
    cursor.execute(
        """
        UPDATE api.runs
        SET status = %s, error_code = %s, finished_at = CURRENT_TIMESTAMP
        WHERE id = %s
        """,
        (status.value, None if error is None else error.value, run_id),
    )
    type_ = (
        RunEventType.RUN_CANCELED
        if status is RunStatus.CANCELED
        else RunEventType.RUN_FAILED
    )
    insert_event(cursor, run_id, EventDetails(type_, error=error))
