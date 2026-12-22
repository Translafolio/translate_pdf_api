"""Translated text blocks and their edits."""

from dataclasses import replace
from uuid import UUID, uuid5, uuid7

from translate_pdf_api.domain.text_block import (
    MAX_EDIT_LENGTH,
    BoundingBox,
    MachineBlock,
    TextBlock,
    edited_blocks,
    show_blocks,
)

from ..support.models import ModelTestCase

_BOX = BoundingBox(1.0, 2.0, 3.0, 4.0)
_HELLO = MachineBlock(2, 1, "Hello", "Hola", _BOX)
_BYE = MachineBlock(2, 2, "Bye", "Adiós", _BOX)


class TextBlockModelsTest(ModelTestCase):
    """The values that describe blocks."""

    def test_models(self) -> None:
        """Every field."""
        self.assertEqual(MAX_EDIT_LENGTH, 10_000)
        self.assert_dataclass(
            BoundingBox, {"x": float, "y": float, "width": float, "height": float}
        )
        self.assert_dataclass(
            MachineBlock,
            {
                "page": int,
                "order": int,
                "source_text": str,
                "translated_text": str,
                "bbox": BoundingBox,
            },
        )
        self.assert_dataclass(
            TextBlock,
            {
                "id": UUID,
                "page": int,
                "order": int,
                "source_text": str,
                "translated_text": str,
                "edited": bool,
                "bbox": BoundingBox,
            },
        )


class BlockIdTest(ModelTestCase):
    """IDs are stable while a block is read the same way."""

    def test_same_block_same_id(self) -> None:
        """Its translation does not matter."""
        run_id = uuid7()

        self.assertEqual(_HELLO.id_in(run_id), uuid5(run_id, "2:1:Hello"))
        self.assertEqual(
            replace(_HELLO, translated_text="Buenas").id_in(run_id),
            _HELLO.id_in(run_id),
        )

    def test_anything_read_differently_changes_it(self) -> None:
        """Page, position, text and run."""
        run_id = uuid7()
        ids = {
            _HELLO.id_in(run_id),
            replace(_HELLO, page=3).id_in(run_id),
            replace(_HELLO, order=2).id_in(run_id),
            replace(_HELLO, source_text="Hello!").id_in(run_id),
            _HELLO.id_in(uuid7()),
        }

        self.assertEqual(len(ids), 5)


class EditsTest(ModelTestCase):
    """Edits replace the machine translation."""

    def setUp(self) -> None:
        """One run with an edit of the second block, and one of a block now gone."""
        self.run_id = uuid7()
        self.edits = {_BYE.id_in(self.run_id): "Chao", uuid7(): "stale"}

    def test_show_blocks(self) -> None:
        """Every block, marked when edited."""
        shown = show_blocks(self.run_id, [_HELLO, _BYE], self.edits)

        self.assertEqual(
            shown,
            [
                TextBlock(_HELLO.id_in(self.run_id), 2, 1, "Hello", "Hola", False, _BOX),
                TextBlock(_BYE.id_in(self.run_id), 2, 2, "Bye", "Chao", True, _BOX),
            ],
        )

    def test_edited_blocks(self) -> None:
        """Only blocks with an edit, and edits of blocks read differently are left out."""
        self.assertEqual(
            edited_blocks(self.run_id, [_HELLO, _BYE], self.edits),
            [replace(_BYE, translated_text="Chao")],
        )
        self.assertEqual(edited_blocks(self.run_id, [_HELLO], self.edits), [])
