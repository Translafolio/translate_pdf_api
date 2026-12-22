"""Bodies about text blocks and their edits."""

from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.block import (
    BlockEditBody,
    BoundingBoxBody,
    RenderBody,
    TextBlockBody,
)
from translate_pdf_api.domain.text_block import BoundingBox, TextBlock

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
            body.model_dump(),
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
            {},
        )


class BlockEditBodyTest(SchemaTestCase):
    """The text that replaces a translation."""

    def test_text(self) -> None:
        """Any text with something to show, and line breaks, up to its limit."""
        self.assert_fields(BlockEditBody, ["translated_text"], {})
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


class RenderBodyTest(SchemaTestCase):
    """Which pages to render again."""

    def test_pages(self) -> None:
        """Every page by default, or chosen ones in order."""
        self.assert_fields(RenderBody, [], {"pages": None})
        self.assertIsNone(RenderBody().to_domain())
        self.assertEqual(RenderBody(pages=[3, 1]).to_domain(), (1, 3))
        self.assert_accepts(RenderBody, {}, "pages", [1], [1500], None)
        self.assert_refuses(RenderBody, {}, "pages", [], [0], [1501], [1, 1], ["1"])
