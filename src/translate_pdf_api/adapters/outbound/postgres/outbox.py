"""Saved events that still have to be sent."""

from dataclasses import dataclass
from uuid import UUID

from psycopg2.extras import execute_values

from ....domain.run import RunEventType
from .database import Database

_BATCH_SIZE = 200


@dataclass(frozen=True)
class UnsentEvent:
    """What a message says about an event. Clients get the rest from the API."""

    run_id: UUID
    sequence: int
    type: RunEventType


class PostgresOutbox:
    """Hand out unsent events, and remember which ones were sent."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def pending(self) -> list[UnsentEvent]:
        """Return the oldest unsent events."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT run_id, sequence, type FROM api.run_events
                WHERE published_at IS NULL
                ORDER BY created_at, run_id, sequence LIMIT %s
                """,
                (_BATCH_SIZE,),
            )
            return [
                UnsentEvent(row[0], row[1], RunEventType(row[2]))
                for row in cursor.fetchall()
            ]

    def mark_published(self, events: list[UnsentEvent]) -> None:
        """Remember that events were sent."""
        with self._database.transaction() as cursor:
            execute_values(
                cursor,
                """
                UPDATE api.run_events e SET published_at = CURRENT_TIMESTAMP
                FROM (VALUES %s) AS sent (run_id, sequence)
                WHERE e.run_id = sent.run_id AND e.sequence = sent.sequence
                """,
                [(event.run_id, event.sequence) for event in events],
            )
