"""Runs in PostgreSQL, for the workers that execute them."""

from datetime import timedelta
from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....application.ports import Claim, Recovered, RunLost
from ....domain.run import (
    MAX_RUN_ATTEMPTS,
    EventDetails,
    RunError,
    RunEventType,
    RunStatus,
)
from .database import Database
from .run_rows import insert_event, llm_from_json, options_from_json

# Runs taken from lost workers in one transaction. The next sweep finds the others.
_RECOVERY_BATCH = 100


class PostgresExecutionStore:
    """Claim runs, save their progress one attempt at a time, and recover lost ones."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def claim(self, run_id: UUID) -> Claim | None:
        """Start an attempt of a queued run, or return None when it isn't queued.

        Messages may arrive twice, so one for a running run is ignored. If its worker
        is gone, recover() queues the run again.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT r.attempts, f.owner_id, r.file_id, r.options, r.llm_settings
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
                user_id=row[1],
                file_id=row[2],
                options=options_from_json(row[3]),
                llm=llm_from_json(row[4]),
            )

    def heartbeat(self, claim: Claim) -> bool:
        """Note that the worker is alive, and tell whether the user asked to cancel."""
        with self._database.transaction() as cursor:
            cancel_requested = _lock(cursor, claim)
            cursor.execute(
                "UPDATE api.runs SET heartbeat_at = CURRENT_TIMESTAMP WHERE id = %s",
                (claim.run_id,),
            )
            return cancel_requested

    def release(self, claim: Claim) -> None:
        """Queue the run again, without counting this attempt."""
        with self._database.transaction() as cursor:
            if _lock(cursor, claim):
                _finish(cursor, claim.run_id, RunStatus.CANCELED)
                return
            cursor.execute(
                "UPDATE api.runs SET attempts = attempts - 1 WHERE id = %s",
                (claim.run_id,),
            )
            _requeue(cursor, claim.run_id)

    def recover(
        self, worker_lost_after: timedelta, resend_job_after: timedelta
    ) -> Recovered:
        """Queue or finish the runs of lost workers, and have lost jobs sent again."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT id, attempts, cancel_requested FROM api.runs
                WHERE status = 'running' AND heartbeat_at < CURRENT_TIMESTAMP - %s
                ORDER BY heartbeat_at LIMIT %s FOR UPDATE SKIP LOCKED
                """,
                (worker_lost_after, _RECOVERY_BATCH),
            )
            lost = cursor.fetchall()
            for run_id, attempts, cancel_requested in lost:
                if cancel_requested:
                    _finish(cursor, run_id, RunStatus.CANCELED)
                elif attempts >= MAX_RUN_ATTEMPTS:
                    _finish(cursor, run_id, RunStatus.FAILED, RunError.WORKER_LOST)
                else:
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


def _requeue(cursor: Cursor, run_id: UUID) -> None:
    """Queue a running run again. Its event also becomes the new job."""
    cursor.execute("UPDATE api.runs SET status = 'queued' WHERE id = %s", (run_id,))
    insert_event(cursor, run_id, EventDetails(RunEventType.RUN_QUEUED))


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
