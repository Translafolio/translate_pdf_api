"""Small pictures, made byte by byte so that they can also lie."""

import struct
import zlib


def png(width: int, height: int, *, stored_rows: int | None = None) -> bytes:
    """Draw a gray PNG. With `stored_rows`, only so many of its rows are there."""
    rows = height if stored_rows is None else stored_rows
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress((b"\0" + b"\x80" * width) * rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", pixels)
        + _chunk(b"IEND", b"")
    )


def _chunk(kind: bytes, content: bytes) -> bytes:
    checksum = zlib.crc32(kind + content)
    return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", checksum)
