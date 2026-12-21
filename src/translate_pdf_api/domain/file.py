"""Uploaded PDFs."""

import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

MAX_FILES = 10_000
MAX_NAME_LENGTH = 255

# Embeddings, overrides and isolates can reorder a name and so disguise its extension.
# The plain direction marks of right-to-left text can't, and stay allowed.
_DIRECTION_CONTROLS = frozenset(
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
# Letters, numbers, punctuation and symbols. The rest is invisible on its own.
_VISIBLE_CATEGORIES = frozenset("LNPS")


def file_name_problem(name: str) -> str | None:
    """Say why a file name can't be used, or return None when it can."""
    if not 1 <= len(name) <= MAX_NAME_LENGTH:
        return f"Use 1 to {MAX_NAME_LENGTH} characters"
    if any(
        character in "/\\" or unicodedata.category(character) == "Cc"
        for character in name
    ):
        return "Slashes and control characters are not allowed"
    if not _DIRECTION_CONTROLS.isdisjoint(name):
        return "Characters that reorder the text are not allowed"
    if not name.strip(" .") or not any(
        unicodedata.category(character)[0] in _VISIBLE_CATEGORIES for character in name
    ):
        return "The name needs a visible character other than dots"
    return None


@dataclass(frozen=True)
class StoredFile:
    """A PDF in one user's account."""

    id: UUID
    name: str
    size_bytes: int
    page_count: int
    created_at: datetime


@dataclass(frozen=True)
class StorageQuota:
    """What the files of one user may add up to."""

    max_bytes: int
    max_files: int = MAX_FILES

    def has_room(self, files: int, used_bytes: int, new_bytes: int) -> bool:
        """Tell whether one more file fits next to the existing ones."""
        return files < self.max_files and used_bytes + new_bytes <= self.max_bytes

    def is_full(self, used_bytes: int) -> bool:
        """Tell whether nothing more fits, such as a PDF of unknown size."""
        return used_bytes >= self.max_bytes


@dataclass(frozen=True)
class Download:
    """A PDF and the name to save it under."""

    name: str
    content: bytes


@dataclass(frozen=True)
class StreamedDownload:
    """A PDF that is read piece by piece, as it may be too large for memory."""

    name: str
    size_bytes: int
    chunks: Iterator[bytes]
