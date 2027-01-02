"""Bodies about text blocks and their edits."""

from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.block import (
    BlockEditBody,
    BlockEditHistoryBody,
    BoundingBoxBody,
    NewBlockBody,
    RenderBody,
    TextBlockBody,
)
from translate_pdf_api.domain.text_block import (
    BlockEdit,
    BoundingBox,
    EditHistoryEntry,
    TextBlock,
)

from .....support.factories import NOW
from .....support.schemas import SchemaTestCase


class TextBlockBodyTest(SchemaTestCase):
    """A block as clients see it."""

    def test_from_domain(self) -> None:
        """Every field, with the box."""
        block = TextBlock(
            uuid7(), 2, 1, "Hello", "Hola", True, BoundingBox(1.0, 2.5, 3.0, 4.0)
        )

        body = TextBlockBody.from_domain(block)

        self.assertEqual(
            body.model_dump(exclude_none=True),
            {
                "id": block.id,
                "page": 2,
                "order": 1,
                "source_text": "Hello",
                "translated_text": "Hola",
                "edited": True,
                "bbox": {"x": 1.0, "y": 2.5, "width": 3.0, "height": 4.0},
            },
        )
        self.assert_fields(BoundingBoxBody, ["x", "y", "width", "height"], {})
        self.assert_fields(
            TextBlockBody,
            [
                "id",
                "page",
                "order",
                "source_text",
                "translated_text",
                "edited",
                "bbox",
            ],
            {
                "added": None,
                "original_bbox": None,
                "original_translated_text": None,
                "background_enabled": None,
                "background_color": None,
                "background_opacity": None,
                "text_opacity": None,
                "font_size": None,
                "show_original": None,
            },
        )

    def test_from_edited_block(self) -> None:
        """A customized block exposes its overrides and original geometry."""
        box = BoundingBox(9, 8, 7, 6)
        edit = BlockEdit(
            "Note", box, False, "#000000", 0, 0.3, font_size=16.5, show_original=True
        )
        block = TextBlock(
            uuid7(),
            2,
            1,
            "Hello",
            "Note",
            True,
            box,
            edit,
            BoundingBox(1, 2, 3, 4),
            "Hola",
        )
        body = TextBlockBody.from_domain(block)
        self.assertEqual(
            body.original_bbox, BoundingBoxBody(x=1, y=2, width=3, height=4)
        )
        self.assertEqual(body.original_translated_text, "Hola")
        self.assertEqual(body.background_enabled, False)
        self.assertEqual(body.background_color, "#000000")
        self.assertEqual(body.background_opacity, 0)
        self.assertEqual(body.text_opacity, 0.3)
        self.assertEqual(body.font_size, 16.5)
        self.assertIs(body.show_original, True)

        added = TextBlock(
            uuid7(), 2, 2, "", "Note", True, box, BlockEdit("Note", box, added_page=2)
        )
        self.assertTrue(TextBlockBody.from_domain(added).added)


class BlockEditBodyTest(SchemaTestCase):
    """The text that replaces a translation."""

    def test_text(self) -> None:
        """Any text with something to show, and line breaks, up to its limit."""
        self.assert_fields(
            BlockEditBody,
            ["translated_text"],
            {
                "bbox": None,
                "background_enabled": None,
                "background_color": None,
                "background_opacity": None,
                "text_opacity": None,
                "font_size": None,
                "show_original": None,
            },
        )
        self.assert_accepts(
            BlockEditBody,
            {},
            "translated_text",
            "a",
            " a ",
            "line\nbreak\r\n",
            "ñ" * 10_000,
        )
        self.assert_refuses(
            BlockEditBody,
            {},
            "translated_text",
            "",
            "   ",
            "\n",
            "a" * 10_001,
            "a\x00",
            "a\tb",
            "a\x7f",
            1,
            None,
        )

    def test_layout_limits_and_reset(self) -> None:
        """Only explicit null resets an override and the layout fields are bounded."""
        text = {"translated_text": "Hola"}
        self.assertEqual(BlockEditBody.model_validate(text).to_layout(), {})
        reset = {
            "bbox": None,
            "text_opacity": None,
            "font_size": None,
            "show_original": None,
        }
        self.assertEqual(BlockEditBody.model_validate(text | reset).to_layout(), reset)
        box = {"x": 1, "y": 2, "width": 3, "height": 4}
        self.assert_accepts(
            NewBlockBody,
            text,
            "bbox",
            box,
            {"x": 0, "y": 0, "width": 0.01, "height": 2000000},
        )
        self.assert_refuses(
            NewBlockBody,
            text,
            "bbox",
            None,
            box | {"x": -1},
            box | {"y": 2000001},
            box | {"width": 0},
            box | {"height": 0.001},
            box | {"x": "1"},
        )
        self.assert_refuses(
            BlockEditBody, text, "background_color", "#000", "FFFFFF", "#GH0000"
        )
        self.assert_refuses(BlockEditBody, text, "background_enabled", "false", 1)
        self.assert_refuses(BlockEditBody, text, "background_opacity", 1.01, -0.5, True)
        self.assert_refuses(BlockEditBody, text, "text_opacity", 1.01, -0.5, "0.5")
        self.assert_accepts(BlockEditBody, text, "font_size", 1, 16.5, 512, None)
        self.assert_refuses(BlockEditBody, text, "font_size", 0.99, 513, True, "16.5")
        self.assert_accepts(BlockEditBody, text, "show_original", True, False, None)
        self.assert_refuses(BlockEditBody, text, "show_original", "false", 1)


class BlockEditHistoryBodyTest(SchemaTestCase):
    """A translation that was replaced."""

    def test_from_domain(self) -> None:
        entry = EditHistoryEntry("Adiós", NOW)

        self.assertEqual(
            BlockEditHistoryBody.from_domain(entry).model_dump(),
            {"translated_text": "Adiós", "replaced_at": NOW},
        )
        self.assert_fields(BlockEditHistoryBody, ["translated_text", "replaced_at"], {})


class RenderBodyTest(SchemaTestCase):
    """Which pages to render again."""

    def test_pages(self) -> None:
        """Every page by default, or chosen ones in order."""
        self.assert_fields(RenderBody, [], {"pages": None})
        self.assertIsNone(RenderBody().to_domain())
        self.assertEqual(RenderBody(pages=[3, 1]).to_domain(), (1, 3))
        self.assert_accepts(RenderBody, {}, "pages", [1], [1500], None)
        self.assert_refuses(RenderBody, {}, "pages", [], [0], [1501], [1, 1], ["1"])
