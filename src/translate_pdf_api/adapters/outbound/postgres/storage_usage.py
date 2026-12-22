"""What one user's storage holds, which the quota limits."""

from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....domain.errors import ApplicationError, ProblemCode
from ....domain.file import StorageQuota, StorageTotals


def storage_usage(cursor: Cursor, user_id: UUID) -> tuple[int, int]:
    """Return how many files the user has, and the bytes of all that the quota counts.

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
            ) + (
                SELECT COALESCE(sum(p.size_bytes), 0)
                FROM api.extracted_pages p
                    JOIN api.runs r ON r.id = p.run_id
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


def storage_totals(cursor: Cursor, user_id: UUID) -> StorageTotals:
    """Count the user's storage as the quota does, split by the files' latest runs."""
    cursor.execute(
        """
        WITH owned AS (
            SELECT c.size_bytes, c.page_count, latest.status
            FROM api.files f
            JOIN api.file_contents c ON c.sha256 = f.content_sha256
            LEFT JOIN LATERAL (
                SELECT r.status FROM api.runs r
                WHERE r.file_id = f.id AND r.kind = 'translation'
                ORDER BY r.id DESC LIMIT 1
            ) latest ON TRUE
            WHERE f.owner_id = %(user)s
        )
        SELECT
            (SELECT count(*) FROM owned),
            (SELECT COALESCE(sum(page_count), 0) FROM owned),
            (SELECT COALESCE(sum(size_bytes), 0) FROM owned),
            (SELECT COALESCE(sum(size_bytes), 0) FROM owned WHERE status = 'completed'),
            (
                SELECT COALESCE(sum(size_bytes), 0) FROM owned
                WHERE status IN ('queued', 'running')
            ),
            (
                SELECT COALESCE(sum(e.size_bytes), 0)
                FROM api.edited_results e
                    JOIN api.runs r ON r.id = e.run_id
                    JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %(user)s
            ),
            (
                SELECT COALESCE(sum(p.size_bytes), 0)
                FROM api.extracted_pages p
                    JOIN api.runs r ON r.id = p.run_id
                    JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %(user)s
            )
        """,
        {"user": user_id},
    )
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError("The database did not count the storage")
    files, pages, file_bytes, translated, in_progress, edited, extracted = (
        int(value) for value in row
    )
    return StorageTotals(
        file_count=files,
        page_count=pages,
        used_bytes=file_bytes + edited + extracted,
        translated_bytes=translated,
        in_progress_bytes=in_progress,
        edited_bytes=edited,
        extracted_bytes=extracted,
    )


def check_not_full(cursor: Cursor, user_id: UUID, quota: StorageQuota) -> None:
    """Raise when nothing more fits, before making something of unknown size."""
    if quota.is_full(storage_usage(cursor, user_id)[1]):
        raise storage_full(quota)


def storage_full(quota: StorageQuota) -> ApplicationError:
    """Build the answer to something that does not fit."""
    return ApplicationError(
        ProblemCode.STORAGE_FULL,
        f"You can store {quota.max_files} files with "
        f"{quota.max_bytes // (1024 * 1024)} MiB in total; delete some first",
    )
