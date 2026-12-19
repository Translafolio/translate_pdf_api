"""A PDF as a row in PostgreSQL's binary COPY format."""

import struct
from io import BytesIO, RawIOBase
from typing import BinaryIO

_SIGNATURE = b"PGCOPY\n\xff\r\n\0"
_COLUMNS = 3


class ContentCopy(RawIOBase):
    """Read the row of a content, taking the PDF from its file piece by piece.

    As a query parameter, the PDF would be in memory several times over.
    """

    def __init__(
        self, sha256: bytes, content: BinaryIO, size_bytes: int, page_count: int
    ) -> None:
        super().__init__()
        # Two unused header fields, then each value after its length.
        start = (
            _SIGNATURE
            + struct.pack("!iih", 0, 0, _COLUMNS)
            + struct.pack("!i", len(sha256))
            + sha256
            + struct.pack("!i", size_bytes)
        )
        end = struct.pack("!iih", 4, page_count, -1)
        self._parts: list[BinaryIO] = [BytesIO(start), content, BytesIO(end)]

    def readable(self) -> bool:
        """Return True, as the row can only be read."""
        return True

    def read(self, size: int = -1, /) -> bytes:
        """Return the next bytes, at most as many as asked for, or none at the end."""
        while self._parts:
            if chunk := self._parts[0].read(size):
                return chunk
            self._parts.pop(0)
        return b""
