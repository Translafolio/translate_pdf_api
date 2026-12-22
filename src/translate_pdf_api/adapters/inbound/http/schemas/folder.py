"""Bodies about folders."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import StringConstraints

from .....domain.folder import Folder
from .base import NO_CONTROL_CHARACTERS, Schema


class FolderInputBody(Schema):
    """The name of a folder."""

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
        NO_CONTROL_CHARACTERS,
    ]


class FileMoveBody(Schema):
    """The folder to put a file into. Null takes it out of its folder."""

    folder_id: UUID | None


class FolderBody(Schema):
    """A folder."""

    id: UUID
    name: str
    file_count: int
    created_at: datetime

    @classmethod
    def from_domain(cls, folder: Folder) -> Self:
        """Describe a folder."""
        return cls(
            id=folder.id,
            name=folder.name,
            file_count=folder.file_count,
            created_at=folder.created_at,
        )
