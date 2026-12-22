"""Bodies about files."""

from datetime import datetime
from typing import Self
from uuid import UUID

from .....domain.file import StorageUsage, StoredFile
from .....domain.run import Run
from .base import Schema
from .run import RunBody


class FileBody(Schema):
    """An uploaded PDF."""

    id: UUID
    name: str
    size_bytes: int
    page_count: int
    translated_pages: int
    folder_id: UUID | None
    created_at: datetime
    latest_run: RunBody | None

    @classmethod
    def from_domain(
        cls, file: StoredFile, latest_run: Run | None, translated_pages: int
    ) -> Self:
        """Describe a file, its newest run and how much of it is translated."""
        return cls(
            id=file.id,
            name=file.name,
            size_bytes=file.size_bytes,
            page_count=file.page_count,
            translated_pages=translated_pages,
            folder_id=file.folder_id,
            created_at=file.created_at,
            latest_run=None if latest_run is None else RunBody.from_domain(latest_run),
        )


class FilePageBody(Schema):
    """One page of files."""

    items: list[FileBody]
    next_cursor: UUID | None


class StorageUsageBody(Schema):
    """What the user's storage holds, and the limits of their quota."""

    file_count: int
    max_files: int
    page_count: int
    used_bytes: int
    max_bytes: int
    translated_bytes: int
    in_progress_bytes: int
    edited_bytes: int
    extracted_bytes: int

    @classmethod
    def from_domain(cls, usage: StorageUsage) -> Self:
        """Describe a user's storage."""
        totals = usage.totals
        return cls(
            file_count=totals.file_count,
            max_files=usage.quota.max_files,
            page_count=totals.page_count,
            used_bytes=totals.used_bytes,
            max_bytes=usage.quota.max_bytes,
            translated_bytes=totals.translated_bytes,
            in_progress_bytes=totals.in_progress_bytes,
            edited_bytes=totals.edited_bytes,
            extracted_bytes=totals.extracted_bytes,
        )
