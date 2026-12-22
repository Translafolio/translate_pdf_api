"""What runs of every kind have in common for their owner: queuing and progress.

Each function works on runs of one kind. A run of another kind does not exist for it,
exactly like one of another user.
"""

from collections import defaultdict
from uuid import UUID, uuid7

from psycopg2.extensions import cursor as Cursor
from psycopg2.extras import Json

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.file import StorageQuota
from ....domain.run import (
    EventDetails,
    RunEvent,
    RunEventType,
    RunKind,
    RunStatus,
    RunStepName,
)
from .extraction_rows import ExtractionOptionsJson
from .run_rows import (
    OptionsJson,
    StepSettingsJson,
    event_from_row,
    finish_run,
    insert_event,
)
from .storage_usage import check_not_full


def take_turn(cursor: Cursor, user_id: UUID) -> None:
    """Make the user's requests take turns.

    Then two can't queue the same work, the limit can't be outrun and the file can't
    be deleted meanwhile.
    """
    cursor.execute("SELECT 1 FROM api.users WHERE id = %s FOR UPDATE", (user_id,))


def check_active_runs(cursor: Cursor, user_id: UUID, max_active: int) -> None:
    """Raise when the user has as many unfinished runs, of any kind, as allowed."""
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


def queue_run(
    cursor: Cursor,
    user_id: UUID,
    file_id: UUID,
    kind: RunKind,
    options: OptionsJson | ExtractionOptionsJson,
    llm: dict[str, StepSettingsJson],
    max_active: int,
    quota: StorageQuota | None = None,
) -> tuple[UUID, bool]:
    """Queue a run, unless an unfinished one does the same, and tell if it is new.

    With a quota, a new run needs storage that is not full yet. The size of what it will
    store is not known, so it may go over.
    """
    take_turn(cursor, user_id)
    cursor.execute(
        "SELECT 1 FROM api.files WHERE owner_id = %s AND id = %s", (user_id, file_id)
    )
    if cursor.fetchone() is None:
        raise not_found()
    stored_options, stored_llm = Json(options), Json(llm)
    if not options["no_cache"]:
        cursor.execute(
            """
            SELECT id FROM api.runs
            WHERE file_id = %s AND kind = %s AND status IN ('queued', 'running')
                AND NOT cancel_requested AND NOT rendering
                AND options = %s AND llm_settings = %s
            ORDER BY id LIMIT 1
            """,
            (file_id, kind.value, stored_options, stored_llm),
        )
        existing = cursor.fetchone()
        if existing is not None:
            return existing[0], False
    check_active_runs(cursor, user_id, max_active)
    if quota is not None:
        check_not_full(cursor, user_id, quota)
    run_id = uuid7()
    cursor.execute(
        """
        INSERT INTO api.runs (id, file_id, kind, options, llm_settings)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (run_id, file_id, kind.value, stored_options, stored_llm),
    )
    insert_event(cursor, run_id, EventDetails(RunEventType.RUN_QUEUED))
    return run_id, True


def list_run_ids(
    cursor: Cursor,
    user_id: UUID,
    kind: RunKind,
    file_id: UUID | None,
    limit: int,
    before: UUID | None,
) -> list[UUID]:
    """Return the IDs of the user's runs, newest first."""
    cursor.execute(
        """
        SELECT r.id FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %(user)s AND r.kind = %(kind)s
          AND (%(file)s::uuid IS NULL OR r.file_id = %(file)s::uuid)
          AND (%(before)s::uuid IS NULL OR r.id < %(before)s::uuid)
        ORDER BY r.id DESC LIMIT %(limit)s
        """,
        {
            "user": user_id,
            "kind": kind.value,
            "file": file_id,
            "before": before,
            "limit": limit,
        },
    )
    return [row[0] for row in cursor.fetchall()]


def cancel_run(cursor: Cursor, user_id: UUID, run_id: UUID, kind: RunKind) -> None:
    """Cancel a queued run, or ask for a running one to be stopped."""
    cursor.execute(
        """
        SELECT r.status FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = %s AND r.kind = %s FOR UPDATE OF r
        """,
        (user_id, run_id, kind.value),
    )
    row = cursor.fetchone()
    if row is None:
        raise not_found()
    status = RunStatus(row[0])
    if status is RunStatus.QUEUED:
        finish_run(cursor, run_id, RunStatus.CANCELED)
    elif status is RunStatus.RUNNING:
        cursor.execute(
            "UPDATE api.runs SET cancel_requested = TRUE WHERE id = %s", (run_id,)
        )
    else:
        raise ApplicationError(ProblemCode.RUN_FINISHED, "The run has already finished")


def delete_run(cursor: Cursor, user_id: UUID, run_id: UUID, kind: RunKind) -> None:
    """Delete a finished run with its events and what it stored, but not its usage."""
    cursor.execute(
        """
        SELECT r.status FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = %s AND r.kind = %s FOR UPDATE OF r
        """,
        (user_id, run_id, kind.value),
    )
    row = cursor.fetchone()
    if row is None:
        raise not_found()
    if not RunStatus(row[0]).is_final:
        raise ApplicationError(ProblemCode.RUN_ACTIVE, "Cancel the run first")
    cursor.execute("DELETE FROM api.runs WHERE id = %s", (run_id,))


def run_status(cursor: Cursor, user_id: UUID, run_id: UUID, kind: RunKind) -> RunStatus:
    """Return the state of one of the user's runs."""
    cursor.execute(
        """
        SELECT r.status FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = %s AND r.kind = %s
        """,
        (user_id, run_id, kind.value),
    )
    row = cursor.fetchone()
    if row is None:
        raise not_found()
    return RunStatus(row[0])


def run_events(
    cursor: Cursor, user_id: UUID, run_id: UUID, kind: RunKind, after: int, limit: int
) -> list[RunEvent]:
    """Return the events of one of the user's runs that follow a sequence number."""
    run_status(cursor, user_id, run_id, kind)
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


def last_events(
    cursor: Cursor, run_ids: list[UUID]
) -> tuple[defaultdict[UUID, dict[RunStepName, EventDetails]], dict[UUID, EventDetails]]:
    """Return the last event of each step of these runs, and their full cache hits."""
    cursor.execute(
        """
        SELECT DISTINCT ON (e.run_id, last_step)
               e.run_id, e.type,
               -- Queued again, a completed run waits for its rendering step only.
               CASE e.type WHEN 'run_queued' THEN 'rendering' ELSE e.step END
                   AS last_step,
               e.page, e.completed_pages, e.cached_pages, e.total_pages, e.error_code
        FROM api.run_events e
        WHERE e.run_id = ANY(%s)
          AND (e.step IS NOT NULL OR e.type IN ('cache_hit', 'run_queued'))
          -- Steps of an attempt that another one replaced don't count.
          AND e.sequence > (
              SELECT COALESCE(MAX(a.sequence), 0) FROM api.run_events a
              WHERE a.run_id = e.run_id AND a.type IN ('run_started', 'run_retried')
          )
        ORDER BY e.run_id, last_step, e.sequence DESC
        """,
        (run_ids,),
    )
    by_step: defaultdict[UUID, dict[RunStepName, EventDetails]] = defaultdict(dict)
    cache_hits: dict[UUID, EventDetails] = {}
    for row in cursor.fetchall():
        event = event_from_row(row[1:])
        if event.step is None:
            cache_hits[row[0]] = event
        else:
            by_step[row[0]][event.step] = event
    return by_step, cache_hits
