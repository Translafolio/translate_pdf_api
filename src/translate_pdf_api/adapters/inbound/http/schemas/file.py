"""Bodies about files."""

from datetime import datetime
from typing import Self
from uuid import UUID

from .....domain.file import StoredFile
from .base import Schema


class FileBody(Schema):
    """An uploaded PDF."""

    id: UUID
    name: str
    size_bytes: int
    page_count: int
    created_at: datetime

    @classmethod
    def from_domain(cls, file: StoredFile) -> Self:
        """Describe a file."""
        return cls(
            id=file.id,
            name=file.name,
            size_bytes=file.size_bytes,
            page_count=file.page_count,
            created_at=file.created_at,
        )


class FilePageBody(Schema):
    """One page of files."""

    items: list[FileBody]
    next_cursor: UUID | None
