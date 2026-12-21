"""What one user's storage holds, which the quota limits."""

from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....domain.errors import ApplicationError, ProblemCode
from ....domain.file import StorageQuota


def storage_usage(cursor: Cursor, user_id: UUID) -> tuple[int, int]:
    """Return how many files the user has, and the bytes of those and edited PDFs.

    Files count in full even when their content is shared. A smaller number would
    reveal that someone else has the same PDF.
    """
    cursor.execute(
        """
        SELECT
            (SELECT count(*) FROM api.files WHERE owner_id = %(user)s),
            (
                SELECT COALESCE(sum(c.size_bytes), 0)
                FROM api.files f JOIN api.file_contents c ON c.sha256 = f.content_sha256
                WHERE f.owner_id = %(user)s
            ) + (
                SELECT COALESCE(sum(e.size_bytes), 0)
                FROM api.edited_results e
                    JOIN api.runs r ON r.id = e.run_id
                    JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %(user)s
            )
        """,
        {"user": user_id},
    )
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError("The database did not count the storage")
    return int(row[0]), int(row[1])


def storage_full(quota: StorageQuota) -> ApplicationError:
    """Build the answer to something that does not fit."""
    return ApplicationError(
        ProblemCode.STORAGE_FULL,
        f"You can store {quota.max_files} files with "
        f"{quota.max_bytes // (1024 * 1024)} MiB in total; delete some first",
    )
