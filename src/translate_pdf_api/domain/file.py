"""Uploaded PDFs."""

import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from .errors import ApplicationError, FieldError, ProblemCode

MAX_FILES = 10_000
MAX_NAME_LENGTH = 255
# The largest first-page picture kept for a PDF.
MAX_THUMBNAIL_BYTES = 4 * 1024 * 1024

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
    folder_id: UUID | None = None

    def check_pages(self, pages: tuple[int, ...] | None) -> None:
        """Raise when the PDF lacks one of these pages. None asks for all of them."""
        if pages is not None and max(pages) > self.page_count:
            raise ApplicationError(
                ProblemCode.PAGE_OUT_OF_RANGE,
                "The PDF does not have all of these pages",
                errors=(FieldError("pages", f"The PDF has {self.page_count} pages"),),
            )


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
class StorageTotals:
    """What one user's storage holds.

    `used_bytes` is what the quota counts: every file in full, edited PDFs and extracted
    text. `translated_bytes` and `in_progress_bytes` split the files by the status of
    their latest run.
    """

    file_count: int
    page_count: int
    used_bytes: int
    translated_bytes: int
    in_progress_bytes: int
    edited_bytes: int
    extracted_bytes: int


@dataclass(frozen=True)
class StorageUsage:
    """A user's storage next to the limits of their quota."""

    totals: StorageTotals
    quota: StorageQuota


@dataclass(frozen=True)
class ByteRange:
    """Consecutive bytes of a file, both ends included."""

    start: int
    end: int

    @property
    def length(self) -> int:
        """Count the bytes."""
        return self.end - self.start + 1


def resolve_range(first: int | None, last: int | None, size: int) -> ByteRange | None:
    """Turn the ends a client asked for into bytes of a file of this size.

    A missing first end asks for the last `last` bytes, and a missing last end for
    everything from `first`. Return None when no byte of the file is asked for.
    """
    if size <= 0:
        return None
    if first is None:
        if last is None or last <= 0:
            return None
        return ByteRange(max(size - last, 0), size - 1)
    if first >= size or (last is not None and last < first):
        return None
    end = size - 1 if last is None else min(last, size - 1)
    return ByteRange(first, end)


@dataclass(frozen=True)
class Download:
    """A PDF and the name to save it under."""

    name: str
    content: bytes


@dataclass(frozen=True)
class StreamedDownload:
    """A PDF that is read piece by piece, as it may be too large for memory.

    `size_bytes` is the size of the whole PDF. With `part`, the pieces hold only
    those bytes.
    """

    name: str
    size_bytes: int
    chunks: Iterator[bytes]
    part: ByteRange | None = None
