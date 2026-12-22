"""Which of a user's files to list."""

from dataclasses import dataclass, field
from enum import StrEnum
from uuid import UUID


class FileRunState(StrEnum):
    """The status of a file's latest run, or `none` for a file without runs."""

    NONE = "none"
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


@dataclass(frozen=True)
class FileFilter:
    """Conditions that a listed file meets. Empty ones match every file."""

    name_contains: str | None = None
    states: frozenset[FileRunState] = field(default_factory=frozenset)
    folder_id: UUID | None = None
    # Only files in no folder. Together with a folder, no file matches.
    unsorted: bool = False

    def name_pattern(self) -> str | None:
        """Give a LIKE pattern that matches the text anywhere, taken literally."""
        if not self.name_contains:
            return None
        escaped = (
            self.name_contains.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        return f"%{escaped}%"
