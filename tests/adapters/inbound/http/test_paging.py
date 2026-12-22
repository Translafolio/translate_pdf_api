"""Pages and cursors."""

import unittest
from dataclasses import dataclass
from uuid import UUID, uuid7

from translate_pdf_api.adapters.inbound.http.paging import (
    DEFAULT_LIMIT,
    split_offset_page,
    split_page,
)


@dataclass
class _Item:
    id: UUID


class PagingTest(unittest.TestCase):
    """One item more than asked for shows that there is a next page."""

    def test_split(self) -> None:
        """The cursor is the last item of a full page."""
        items = [_Item(uuid7()) for _ in range(3)]

        self.assertEqual(split_page(items, 2), (items[:2], items[1].id))
        self.assertEqual(split_page(items, 3), (items, None))
        self.assertEqual(split_page(items[:0], 3), ([], None))

    def test_split_by_offset(self) -> None:
        """The next offset skips what was already returned."""
        self.assertEqual(split_offset_page([1, 2, 3], 2, 4), ([1, 2], 6))
        self.assertEqual(split_offset_page([1, 2, 3], 3, 4), ([1, 2, 3], None))

    def test_default(self) -> None:
        """The size of a page when none is asked for."""
        self.assertEqual(DEFAULT_LIMIT, 50)
