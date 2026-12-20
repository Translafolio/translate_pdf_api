"""A PDF as a row of PostgreSQL's binary format."""

import struct
import unittest
from functools import partial
from io import BytesIO

from translate_pdf_api.adapters.outbound.postgres.content_copy import ContentCopy


class ContentCopyTest(unittest.TestCase):
    """Header, three values and the end marker."""

    def setUp(self) -> None:
        """The expected bytes of one row."""
        self.sha256 = bytes(range(32))
        self.expected = (
            b"PGCOPY\n\xff\r\n\0"
            + struct.pack("!iih", 0, 0, 3)
            + struct.pack("!i", 32)
            + self.sha256
            + struct.pack("!i", 4)
            + b"%PDF"
            + struct.pack("!iih", 4, 7, -1)
        )

    def _copy(self) -> ContentCopy:
        return ContentCopy(self.sha256, BytesIO(b"%PDF"), 4, 7)

    def test_row(self) -> None:
        """Read in pieces of any size."""
        for size in (1, 5, 4096):
            with self.subTest(size=size):
                copy = self._copy()
                pieces = list(iter(partial(copy.read, size), b""))
                self.assertEqual(b"".join(pieces), self.expected)
                self.assertTrue(all(len(piece) <= size for piece in pieces))

    def test_readable(self) -> None:
        """It can only be read."""
        self.assertTrue(self._copy().readable())
        self.assertFalse(self._copy().writable())
