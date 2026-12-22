"""Folders that a user sorts files into."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

MAX_FOLDERS = 500


@dataclass(frozen=True)
class Folder:
    """A user's folder, and how many files are in it."""

    id: UUID
    name: str
    file_count: int
    created_at: datetime
