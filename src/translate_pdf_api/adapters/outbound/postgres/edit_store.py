"""Edits of translated text in PostgreSQL, for the users who own their runs."""

from datetime import timedelta
from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....domain.errors import not_found
from ....domain.text_block import (
    BlockEdit,
    BlockLayoutPatch,
    BoundingBox,
    EditHistoryEntry,
    MachineBlock,
)
from .database import Database

type _EditRow = tuple[
    str,
    int | None,
    float | None,
    float,
    float,
    float,
    bool | None,
    str | None,
    float | None,
    float | None,
    float | None,
    bool | None,
]


class PostgresEditStore:
    """Keep users' text boxes and changes, by run and block."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def load_edits(self, user_id: UUID, run_id: UUID) -> dict[UUID, BlockEdit]:
        """Return the run's edits by block ID."""
        with self._database.transaction() as cursor:
            return read_run_edits(cursor, user_id, run_id)

    def save_edit(
        self,
        user_id: UUID,
        run_id: UUID,
        block_id: UUID,
        text: str,
        layout: BlockLayoutPatch,
        *,
        machine: MachineBlock | None = None,
        added_page: int | None = None,
    ) -> BlockEdit:
        """Apply an edit and record any replaced text in the same transaction."""
        with self._database.transaction() as cursor:
            _lock_translation(cursor, user_id, run_id)
            previous = _find_edit(cursor, run_id, block_id)
            if previous is None and machine is None and added_page is None:
                raise not_found()
            baseline = previous or BlockEdit(
                machine.translated_text if machine is not None else text,
                added_page=added_page,
            )
            edit = baseline.updated(text, layout, machine)
            if edit != previous:
                if baseline.translated_text != text:
                    _record_previous_text(
                        cursor, run_id, block_id, baseline.translated_text
                    )
                if edit is None:
                    _remove_edit(cursor, run_id, block_id)
                else:
                    _write_edit(cursor, run_id, block_id, edit)
            return edit or BlockEdit(text)

    def history(
        self, user_id: UUID, run_id: UUID, block_id: UUID
    ) -> list[EditHistoryEntry]:
        """Return the block's previous text values, newest first."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT h.translated_text, h.replaced_at
                FROM api.run_edit_history h
                    JOIN api.runs r ON r.id = h.run_id
                    JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND h.run_id = %s AND h.block_id = %s
                ORDER BY h.replaced_at DESC, h.id DESC
                """,
                (user_id, run_id, block_id),
            )
            return [
                EditHistoryEntry(str(row[0]), row[1]) for row in cursor.fetchall()
            ]

    def delete_edit(
        self,
        user_id: UUID,
        run_id: UUID,
        block_id: UUID,
        *,
        machine_text: str | None = None,
    ) -> None:
        """Reset a machine block or remove an added box."""
        with self._database.transaction() as cursor:
            _lock_translation(cursor, user_id, run_id)
            previous = _find_edit(cursor, run_id, block_id)
            if previous is None:
                return
            if previous.added_page is not None:
                cursor.execute(
                    "DELETE FROM api.run_edit_history WHERE run_id = %s AND block_id = %s",
                    (run_id, block_id),
                )
            elif previous.translated_text != machine_text:
                _record_previous_text(
                    cursor, run_id, block_id, previous.translated_text
                )
            _remove_edit(cursor, run_id, block_id)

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


def read_run_edits(
    cursor: Cursor, user_id: UUID, run_id: UUID
) -> dict[UUID, BlockEdit]:
    """Read the owner's edits inside a listing or render transaction."""
    cursor.execute(
        """
        SELECT e.block_id, e.translated_text, e.added_page, e.x, e.y, e.width, e.height,
               e.background_enabled, e.background_color, e.background_opacity,
               e.text_opacity, e.font_size, e.show_original
        FROM api.run_edits e
            JOIN api.runs r ON r.id = e.run_id
            JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND e.run_id = %s
        """,
        (user_id, run_id),
    )
    return {row[0]: _edit_from_row(row[1:]) for row in cursor.fetchall()}


def _edit_from_row(row: _EditRow) -> BlockEdit:
    (
        text,
        page,
        x,
        y,
        width,
        height,
        background,
        color,
        background_opacity,
        text_opacity,
        font_size,
        show_original,
    ) = row
    return BlockEdit(
        text,
        bbox=None if x is None else BoundingBox(x, y, width, height),
        background_enabled=background,
        background_color=color,
        background_opacity=background_opacity,
        text_opacity=text_opacity,
        added_page=page,
        font_size=font_size,
        show_original=show_original,
    )


def _lock_translation(cursor: Cursor, user_id: UUID, run_id: UUID) -> None:
    cursor.execute(
        """
        SELECT r.id
        FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = %s AND r.kind = 'translation'
        FOR UPDATE OF r
        """,
        (user_id, run_id),
    )
    if cursor.fetchone() is None:
        raise not_found()


def _find_edit(cursor: Cursor, run_id: UUID, block_id: UUID) -> BlockEdit | None:
    cursor.execute(
        """
        SELECT translated_text, added_page, x, y, width, height,
               background_enabled, background_color, background_opacity,
               text_opacity, font_size, show_original
        FROM api.run_edits WHERE run_id = %s AND block_id = %s
        """,
        (run_id, block_id),
    )
    row = cursor.fetchone()
    return None if row is None else _edit_from_row(row)


def _record_previous_text(
    cursor: Cursor, run_id: UUID, block_id: UUID, text: str
) -> None:
    cursor.execute(
        """
        INSERT INTO api.run_edit_history (run_id, block_id, translated_text)
        VALUES (%s, %s, %s)
        """,
        (run_id, block_id, text),
    )


def _remove_edit(cursor: Cursor, run_id: UUID, block_id: UUID) -> None:
    cursor.execute(
        "DELETE FROM api.run_edits WHERE run_id = %s AND block_id = %s",
        (run_id, block_id),
    )


def _write_edit(cursor: Cursor, run_id: UUID, block_id: UUID, edit: BlockEdit) -> None:
    bbox = edit.bbox
    geometry = (
        (None, None, None, None)
        if bbox is None
        else (bbox.x, bbox.y, bbox.width, bbox.height)
    )
    cursor.execute(
        """
        INSERT INTO api.run_edits (
            run_id, block_id, translated_text, added_page, x, y, width, height,
            background_enabled, background_color, background_opacity,
            text_opacity, font_size, show_original
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (run_id, block_id) DO UPDATE SET (
            translated_text, added_page, x, y, width, height,
            background_enabled, background_color, background_opacity,
            text_opacity, font_size, show_original
        ) = (
            EXCLUDED.translated_text, EXCLUDED.added_page,
            EXCLUDED.x, EXCLUDED.y, EXCLUDED.width, EXCLUDED.height,
            EXCLUDED.background_enabled, EXCLUDED.background_color,
            EXCLUDED.background_opacity, EXCLUDED.text_opacity,
            EXCLUDED.font_size, EXCLUDED.show_original
        )
        """,
        (
            run_id,
            block_id,
            edit.translated_text,
            edit.added_page,
            *geometry,
            edit.background_enabled,
            edit.background_color,
            edit.background_opacity,
            edit.text_opacity,
            edit.font_size,
            edit.show_original,
        ),
    )
