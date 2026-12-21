"""Uploaded PDFs in PostgreSQL."""

import hashlib
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid7

from psycopg2.extensions import cursor as Cursor

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.file import StorageQuota, StoredFile, StreamedDownload
from .content_copy import ContentCopy
from .content_lock import lock_content
from .database import Database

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
                SELECT f.id, f.name, c.size_bytes, c.page_count, f.created_at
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
                SELECT f.id, f.name, c.size_bytes, c.page_count, f.created_at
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
        self, user_id: UUID, limit: int, before: UUID | None
    ) -> list[StoredFile]:
        """Return the user's files, newest first."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT f.id, f.name, c.size_bytes, c.page_count, f.created_at
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %(user)s
                  AND (%(before)s::uuid IS NULL OR f.id < %(before)s::uuid)
                ORDER BY f.id DESC LIMIT %(limit)s
                """,
                {"user": user_id, "before": before, "limit": limit},
            )
            return [StoredFile(*row) for row in cursor.fetchall()]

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

    def stream_content(self, user_id: UUID, file_id: UUID) -> StreamedDownload:
        """Return the PDF of one of the user's files, read as it is sent."""
        file = self.get_file(user_id, file_id)
        chunks = self._read_chunks(user_id, file_id, file.size_bytes)
        return StreamedDownload(file.name, file.size_bytes, chunks)

    def _read_chunks(
        self, user_id: UUID, file_id: UUID, size_bytes: int
    ) -> Iterator[bytes]:
        """Read a content, borrowing a connection only while a piece is read.

        A content never changes, so the pieces always fit together. It can be deleted
        meanwhile, which ends the download with an error.
        """
        for position in range(1, size_bytes + 1, _CHUNK_BYTES):
            with self._database.transaction() as cursor:
                cursor.execute(
                    """
                    SELECT substring(c.content FROM %s FOR %s)
                    FROM api.files f
                    JOIN api.file_contents c ON c.sha256 = f.content_sha256
                    WHERE f.owner_id = %s AND f.id = %s
                    """,
                    (position, _CHUNK_BYTES, user_id, file_id),
                )
                row = cursor.fetchone()
            if row is None:
                raise not_found()
            yield bytes(row[0])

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
    """Raise when a new file does not fit.

    Files count in full even when their content is shared. A smaller number would
    reveal that someone else has the same PDF.
    """
    cursor.execute(
        """
        SELECT count(*), COALESCE(sum(c.size_bytes), 0)
        FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
        WHERE f.owner_id = %s
        """,
        (user_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError("The database did not count the files")
    if not quota.has_room(int(row[0]), int(row[1]), new_bytes):
        raise ApplicationError(
            ProblemCode.STORAGE_FULL,
            f"You can store {quota.max_files} files with "
            f"{quota.max_bytes // (1024 * 1024)} MiB in total; delete some first",
        )
