"""Uploaded PDFs."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class StoredFile:
    """A PDF in one user's account."""

    id: UUID
    name: str
    size_bytes: int
    page_count: int
    created_at: datetime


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
