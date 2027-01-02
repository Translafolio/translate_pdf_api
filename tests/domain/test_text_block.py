"""Translated text blocks and their edits."""

from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid5, uuid7

from translate_pdf_api.domain.text_block import (
    MAX_EDIT_LENGTH,
    BlockEdit,
    BoundingBox,
    EditHistoryEntry,
    MachineBlock,
    TextBlock,
    show_added_box,
    show_block,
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
                "edit": BlockEdit | None,
                "original_bbox": BoundingBox | None,
                "original_translated_text": str | None,
            },
            {"edit": None, "original_bbox": None, "original_translated_text": None},
        )
        self.assert_dataclass(
            EditHistoryEntry,
            {"translated_text": str, "replaced_at": datetime},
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
        self.added_id = uuid7()
        self.edit = BlockEdit(
            "Chao", BoundingBox(9, 8, 7, 6), False, "#FF0000", 0.2, 0.3
        )
        self.added = BlockEdit("Note", _BOX, added_page=2)
        self.edits = {
            _BYE.id_in(self.run_id): self.edit,
            uuid7(): BlockEdit("stale"),
            self.added_id: self.added,
            uuid7(): BlockEdit("another page", _BOX, added_page=3),
        }

    def test_show_blocks(self) -> None:
        """Every block, marked when edited."""
        shown = show_blocks(self.run_id, 2, [_HELLO, _BYE], self.edits)

        self.assertEqual(
            shown,
            [
                TextBlock(
                    _HELLO.id_in(self.run_id), 2, 1, "Hello", "Hola", False, _BOX
                ),
                TextBlock(
                    _BYE.id_in(self.run_id),
                    2,
                    2,
                    "Bye",
                    "Chao",
                    True,
                    BoundingBox(9, 8, 7, 6),
                    self.edit,
                    _BOX,
                    "Adiós",
                ),
                TextBlock(self.added_id, 2, 3, "", "Note", True, _BOX, self.added),
            ],
        )

    def test_style_only(self) -> None:
        """Style overrides count as an edit and keep the original geometry and text."""
        edit = BlockEdit("Hola", text_opacity=0, font_size=16.5, show_original=True)
        shown = show_block(self.run_id, _HELLO, edit)

        self.assertTrue(shown.edited)
        self.assertIsNone(shown.original_bbox)
        self.assertIsNone(shown.original_translated_text)
        self.assertEqual(shown.bbox, _BOX)
        self.assertFalse(show_block(self.run_id, _HELLO, BlockEdit("Hola")).edited)
        self.assertEqual(edit.updated("Hola", {}, _HELLO), edit)
        self.assertIsNone(
            edit.updated(
                "Hola",
                {
                    "bbox": _BOX,
                    "text_opacity": None,
                    "font_size": None,
                    "show_original": None,
                },
                _HELLO,
            )
        )

    def test_added_box_keeps_geometry(self) -> None:
        """Resetting an added box's geometry keeps its last position."""
        self.assertEqual(
            self.added.updated("New note", {"bbox": None}, None),
            BlockEdit("New note", _BOX, added_page=2),
        )
        self.assertEqual(
            self.added.updated("Note", {"bbox": BoundingBox(5, 6, 7, 8)}, None),
            BlockEdit("Note", BoundingBox(5, 6, 7, 8), added_page=2),
        )

    def test_added_box_requires_geometry_and_page(self) -> None:
        """Incomplete records cannot be displayed as added text boxes."""
        for edit in (BlockEdit("Note", _BOX), BlockEdit("Note", added_page=2)):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                show_added_box(self.added_id, 3, edit)
