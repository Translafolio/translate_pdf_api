"""Uploaded PDFs in PostgreSQL."""

import hashlib
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid7

from psycopg2.extensions import cursor as Cursor

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.file import (
    ByteRange,
    StorageQuota,
    StorageTotals,
    StoredFile,
    StreamedDownload,
)
from ....domain.file_filter import FileFilter
from .content_copy import ContentCopy
from .content_lock import lock_content
from .database import Database
from .storage_usage import storage_full, storage_totals, storage_usage

# PDFs are read in pieces of this size, so that large ones never fill the memory.
_CHUNK_BYTES = 1024 * 1024


class PostgresFileStore:
    """Keep private files over contents that are stored once."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def add_file(
        self,
        user_id: UUID,
        name: str,
        content: Path,
        page_count: int,
        quota: StorageQuota,
    ) -> tuple[StoredFile, bool]:
        """Add a file unless the user has it, and its content unless anyone has it."""
        with content.open("rb") as source:
            sha256 = hashlib.file_digest(source, "sha256").digest()
        size_bytes = content.stat().st_size
        with self._database.transaction() as cursor:
            # Uploads of one user take turns, so that they can't outrun the quota.
            # Deletions lock the account before the content, so this does as well.
            cursor.execute(
                "SELECT 1 FROM api.users WHERE id = %s FOR NO KEY UPDATE", (user_id,)
            )
            if cursor.fetchone() is None:
                # The account was deleted during the upload.
                raise ApplicationError(ProblemCode.UNAUTHENTICATED, "Sign in first")
            lock_content(cursor, sha256)
            cursor.execute(
                """
                SELECT f.id, f.name, c.size_bytes, c.page_count, f.created_at,
                       f.folder_id
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %s AND f.content_sha256 = %s
                ORDER BY f.id DESC LIMIT 1
                """,
                (user_id, sha256),
            )
            existing = cursor.fetchone()
            if existing is not None:
                return StoredFile(*existing), False
            _check_quota(cursor, user_id, size_bytes, quota)
            cursor.execute(
                "SELECT 1 FROM api.file_contents WHERE sha256 = %s", (sha256,)
            )
            if cursor.fetchone() is None:
                with content.open("rb") as source:
                    cursor.copy_expert(
                        """
                        COPY api.file_contents (sha256, content, page_count)
                        FROM STDIN (FORMAT binary)
                        """,
                        ContentCopy(sha256, source, size_bytes, page_count),
                    )
            file_id = uuid7()
            cursor.execute(
                """
                INSERT INTO api.files (id, owner_id, name, content_sha256)
                VALUES (%s, %s, %s, %s) RETURNING created_at
                """,
                (file_id, user_id, name, sha256),
            )
            row = cursor.fetchone()
        if row is None:
            raise RuntimeError("The database did not return the new file")
        return StoredFile(file_id, name, size_bytes, page_count, row[0]), True

    def get_file(self, user_id: UUID, file_id: UUID) -> StoredFile:
        """Return one of the user's files."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT f.id, f.name, c.size_bytes, c.page_count, f.created_at,
                       f.folder_id
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %s AND f.id = %s
                """,
                (user_id, file_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise not_found()
        return StoredFile(*row)

    def list_files(
        self, user_id: UUID, limit: int, before: UUID | None, file_filter: FileFilter
    ) -> list[StoredFile]:
        """Return the user's files that match the filter, newest first."""
        states = sorted(file_filter.states) or None
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT f.id, f.name, c.size_bytes, c.page_count, f.created_at,
                       f.folder_id
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                LEFT JOIN LATERAL (
                    SELECT r.status FROM api.runs r
                    WHERE r.file_id = f.id AND r.kind = 'translation'
                    ORDER BY r.id DESC LIMIT 1
                ) latest ON TRUE
                WHERE f.owner_id = %(user)s
                  AND (%(before)s::uuid IS NULL OR f.id < %(before)s::uuid)
                  AND (%(pattern)s::text IS NULL OR f.name ILIKE %(pattern)s::text)
                  AND (
                      %(states)s::text[] IS NULL
                      OR COALESCE(latest.status::text, 'none') = ANY(%(states)s::text[])
                  )
                  AND (%(folder)s::uuid IS NULL OR f.folder_id = %(folder)s::uuid)
                  AND (NOT %(unsorted)s OR f.folder_id IS NULL)
                ORDER BY f.id DESC LIMIT %(limit)s
                """,
                {
                    "user": user_id,
                    "before": before,
                    "pattern": file_filter.name_pattern(),
                    "states": states,
                    "folder": file_filter.folder_id,
                    "unsorted": file_filter.unsorted,
                    "limit": limit,
                },
            )
            return [StoredFile(*row) for row in cursor.fetchall()]

    def storage_totals(self, user_id: UUID) -> StorageTotals:
        """Count what the user's storage holds."""
        with self._database.transaction() as cursor:
            return storage_totals(cursor, user_id)

    def load_content(self, user_id: UUID, file_id: UUID) -> bytes:
        """Return the PDF of one of the user's files."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT c.content
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %s AND f.id = %s
                """,
                (user_id, file_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise not_found()
        return bytes(row[0])

    def stream_content(
        self, user_id: UUID, file_id: UUID, part: ByteRange | None = None
    ) -> StreamedDownload:
        """Return the PDF of one of the user's files, or some of its bytes."""
        file = self.get_file(user_id, file_id)
        sent = part or ByteRange(0, file.size_bytes - 1)
        chunks = self._read_chunks(user_id, file_id, sent)
        return StreamedDownload(file.name, file.size_bytes, chunks, part)

    def _read_chunks(
        self, user_id: UUID, file_id: UUID, sent: ByteRange
    ) -> Iterator[bytes]:
        """Read a content, borrowing a connection only while a piece is read.

        A content never changes, so the pieces always fit together. It can be deleted
        meanwhile, which ends the download with an error.
        """
        # SQL counts bytes from 1.
        last = sent.end + 1
        for position in range(sent.start + 1, last + 1, _CHUNK_BYTES):
            with self._database.transaction() as cursor:
                cursor.execute(
                    """
                    SELECT substring(c.content FROM %s FOR %s)
                    FROM api.files f
                    JOIN api.file_contents c ON c.sha256 = f.content_sha256
                    WHERE f.owner_id = %s AND f.id = %s
                    """,
                    (
                        position,
                        min(_CHUNK_BYTES, last - position + 1),
                        user_id,
                        file_id,
                    ),
                )
                row = cursor.fetchone()
            if row is None:
                raise not_found()
            yield bytes(row[0])

    def get_thumbnail(self, user_id: UUID, file_id: UUID) -> bytes | None:
        """Return the first-page picture of one of the user's files, if drawn.

        Raises when it can't be drawn, as for a file that does not exist.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT c.thumbnail, c.thumbnail_failed
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %s AND f.id = %s
                """,
                (user_id, file_id),
            )
            row = cursor.fetchone()
        if row is None or row[1]:
            raise not_found()
        return None if row[0] is None else bytes(row[0])

    def save_thumbnail(
        self, user_id: UUID, file_id: UUID, image: bytes | None
    ) -> None:
        """Keep a first-page picture with the content, unless one is kept already.

        None means that it can't be drawn. Equal PDFs share either, as they share the
        content.
        """
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                UPDATE api.file_contents c SET thumbnail = %s, thumbnail_failed = %s
                FROM api.files f
                WHERE f.content_sha256 = c.sha256 AND f.owner_id = %s AND f.id = %s
                  AND c.thumbnail IS NULL
                """,
                (image, image is None, user_id, file_id),
            )

    def delete_file(self, user_id: UUID, file_id: UUID) -> None:
        """Delete a file and its runs, and its content when nobody else uses it."""
        with self._database.transaction() as cursor:
            # Runs are created under the same lock, so none can start meanwhile.
            cursor.execute(
                "SELECT 1 FROM api.users WHERE id = %s FOR UPDATE", (user_id,)
            )
            cursor.execute(
                """
                SELECT content_sha256 FROM api.files WHERE owner_id = %s AND id = %s
                """,
                (user_id, file_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise not_found()
            cursor.execute(
                """
                SELECT 1 FROM api.runs
                WHERE file_id = %s AND status IN ('queued', 'running') LIMIT 1
                """,
                (file_id,),
            )
            if cursor.fetchone() is not None:
                raise ApplicationError(
                    ProblemCode.RUN_ACTIVE, "Cancel the file's active run first"
                )
            sha256 = bytes(row[0])
            lock_content(cursor, sha256)
            cursor.execute("DELETE FROM api.files WHERE id = %s", (file_id,))
            cursor.execute(
                """
                DELETE FROM api.file_contents
                WHERE sha256 = %(sha256)s AND NOT EXISTS (
                    SELECT 1 FROM api.files WHERE content_sha256 = %(sha256)s
                )
                """,
                {"sha256": sha256},
            )


def _check_quota(
    cursor: Cursor, user_id: UUID, new_bytes: int, quota: StorageQuota
) -> None:
    """Raise when a new file does not fit next to what the user stores."""
    files, used_bytes = storage_usage(cursor, user_id)
    if not quota.has_room(files, used_bytes, new_bytes):
        raise storage_full(quota)
