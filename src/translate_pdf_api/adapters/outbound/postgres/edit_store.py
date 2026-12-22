"""Edits of translated text in PostgreSQL, for the users who own their runs."""

from datetime import timedelta
from uuid import UUID

from ....domain.errors import not_found
from .database import Database


class PostgresEditStore:
    """Keep the translations that users wrote, by run and block."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def load_edits(self, user_id: UUID, run_id: UUID) -> dict[UUID, str]:
        """Return the run's edits by block ID."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT e.block_id, e.translated_text
                FROM api.run_edits e
                    JOIN api.runs r ON r.id = e.run_id
                    JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND e.run_id = %s
                """,
                (user_id, run_id),
            )
            return {row[0]: str(row[1]) for row in cursor.fetchall()}

    def save_edit(self, user_id: UUID, run_id: UUID, block_id: UUID, text: str) -> None:
        """Save or replace one edit, or raise when the run does not exist."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO api.run_edits (run_id, block_id, translated_text)
                SELECT r.id, %s, %s
                FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.id = %s AND r.kind = 'translation'
                ON CONFLICT (run_id, block_id)
                    DO UPDATE SET translated_text = EXCLUDED.translated_text
                """,
                (block_id, text, user_id, run_id),
            )
            if cursor.rowcount == 0:
                raise not_found()

    def delete_edit(self, user_id: UUID, run_id: UUID, block_id: UUID) -> None:
        """Remove one edit, if there is one."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                DELETE FROM api.run_edits e
                USING api.runs r, api.files f
                WHERE r.id = e.run_id AND f.id = r.file_id
                  AND f.owner_id = %s AND e.run_id = %s AND e.block_id = %s
                """,
                (user_id, run_id, block_id),
            )

    def delete_unused(self, unused_for: timedelta) -> int:
        """Delete the PDFs rendered with edits of every user, unused for this long.

        The edits stay, so rendering again recreates a PDF.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                "DELETE FROM api.edited_results WHERE used_at < CURRENT_TIMESTAMP - %s",
                (unused_for,),
            )
            return int(cursor.rowcount)
