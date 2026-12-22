"""The options of each tool."""

from uuid import uuid7

from pydantic import ValidationError

from translate_pdf_api.adapters.inbound.http.schemas.tools import (
    ArrangeOptionsBody,
    CompressOptionsBody,
    ImagesToPdfOptionsBody,
    MergeOptionsBody,
    PageRangeBody,
    RotateOptionsBody,
    SplitOptionsBody,
    ToolImageBody,
    ToolInputBody,
)
from translate_pdf_api.domain.tools import (
    ArrangePdf,
    Compression,
    CompressPdf,
    ImagesToPdf,
    MergePdfs,
    PageMargin,
    PageOrientation,
    PageRange,
    PageSize,
    RotatePdf,
    SplitPdf,
    ToolRequest,
)

from .....support.schemas import SchemaTestCase

_SENT: dict[str, object] = {"file_id": None}
_BAD_PAGES: tuple[object, ...] = ([], [0], [1501], [1, 1], ["1"], [1.5], [True])


class InputTest(SchemaTestCase):
    """A stored file or a sent one."""

    def test_file_id(self) -> None:
        """It has to be said, even when it is null."""
        self.assert_fields(ToolInputBody, ["file_id"], {})
        self.assert_accepts(ToolInputBody, {}, "file_id", None, str(uuid7()))
        self.assert_refuses(ToolInputBody, {}, "file_id", "", "a", 1)
        self.assert_refuses(ToolInputBody, _SENT, "name", "a.pdf")


class MergeOptionsTest(SchemaTestCase):
    """Two PDFs or more."""

    def test_inputs(self) -> None:
        """From 2 to 20, in order."""
        self.assert_fields(MergeOptionsBody, ["inputs"], {})
        self.assert_accepts(MergeOptionsBody, {}, "inputs", [_SENT] * 2, [_SENT] * 20)
        self.assert_refuses(
            MergeOptionsBody, {}, "inputs", [], [_SENT], [_SENT] * 21, None
        )

    def test_to_domain(self) -> None:
        """The order stays."""
        file_id = uuid7()
        body = MergeOptionsBody.model_validate(
            {"inputs": [_SENT, {"file_id": file_id}, _SENT]}
        )

        self.assertEqual(
            body.to_domain(), ToolRequest(MergePdfs(), (None, file_id, None))
        )


class SplitOptionsTest(SchemaTestCase):
    """Ranges of pages."""

    def test_range(self) -> None:
        """Both ends are pages, in order."""
        self.assert_fields(PageRangeBody, ["first", "last"], {})
        self.assert_accepts(PageRangeBody, {"last": 1500}, "first", 1, 1500)
        self.assert_accepts(PageRangeBody, {"first": 2}, "last", 2, 1500)
        for field, other in (("first", "last"), ("last", "first")):
            self.assert_refuses(PageRangeBody, {other: 1}, field, 0, 1501, "1", None)
        with self.assertRaisesRegex(ValidationError, "can't be before the first"):
            PageRangeBody(first=2, last=1)

    def test_ranges(self) -> None:
        """From 1 to 100, which may overlap."""
        pages = {"first": 1, "last": 2}
        base = {"input": _SENT}
        self.assert_fields(SplitOptionsBody, ["input", "ranges"], {})
        self.assert_accepts(SplitOptionsBody, base, "ranges", [pages], [pages] * 100)
        self.assert_refuses(SplitOptionsBody, base, "ranges", [], [pages] * 101, None)
        body = SplitOptionsBody.model_validate(base | {"ranges": [pages] * 2})
        self.assertEqual(
            body.to_domain(),
            ToolRequest(SplitPdf((PageRange(1, 2), PageRange(1, 2))), (None,)),
        )


class CompressOptionsTest(SchemaTestCase):
    """How small."""

    def test_level(self) -> None:
        """Medium, unless chosen."""
        base = {"input": _SENT}
        self.assert_fields(
            CompressOptionsBody, ["input"], {"level": Compression.MEDIUM}
        )
        self.assert_accepts(CompressOptionsBody, base, "level", "low", "medium", "high")
        self.assert_refuses(CompressOptionsBody, base, "level", "", "HIGH", 1, None)
        body = CompressOptionsBody.model_validate(base | {"level": "high"})
        self.assertEqual(
            body.to_domain(), ToolRequest(CompressPdf(Compression.HIGH), (None,))
        )


class RotateOptionsTest(SchemaTestCase):
    """How far, and which pages."""

    def test_turns_and_pages(self) -> None:
        """All pages, unless chosen."""
        base = {"input": _SENT, "quarter_turns": 1}
        self.assert_fields(RotateOptionsBody, ["input", "quarter_turns"], {"pages": None})
        self.assert_accepts(RotateOptionsBody, base, "quarter_turns", 1, 2, 3)
        self.assert_refuses(
            RotateOptionsBody, base, "quarter_turns", 0, 4, -1, "1", True, None
        )
        self.assert_accepts(
            RotateOptionsBody, base, "pages", None, [3, 1], list(range(1, 1501))
        )
        self.assert_refuses(RotateOptionsBody, base, "pages", *_BAD_PAGES)

    def test_to_domain(self) -> None:
        """With and without pages."""
        for pages, expected in ((None, None), ([3, 1], (3, 1))):
            with self.subTest(pages=pages):
                body = RotateOptionsBody.model_validate(
                    {"input": _SENT, "quarter_turns": 3, "pages": pages}
                )
                self.assertEqual(
                    body.to_domain(), ToolRequest(RotatePdf(3, expected), (None,))
                )


class ArrangeOptionsTest(SchemaTestCase):
    """Pages in a new order."""

    def test_pages(self) -> None:
        """Each at most once, and the order stays."""
        base = {"input": _SENT}
        self.assert_fields(ArrangeOptionsBody, ["input", "pages"], {})
        self.assert_accepts(ArrangeOptionsBody, base, "pages", [1], [1500, 1])
        self.assert_refuses(ArrangeOptionsBody, base, "pages", None, *_BAD_PAGES)
        body = ArrangeOptionsBody.model_validate(base | {"pages": [3, 1, 2]})
        self.assertEqual(
            body.to_domain(), ToolRequest(ArrangePdf((3, 1, 2)), (None,))
        )


class ImagesToPdfOptionsTest(SchemaTestCase):
    """Pages for pictures."""

    def test_fields(self) -> None:
        """A4 in portrait with a small margin, unless chosen."""
        base: dict[str, object] = {"images": [{}]}
        self.assert_fields(ToolImageBody, [], {"quarter_turns": 0})
        self.assert_accepts(ToolImageBody, {}, "quarter_turns", 0, 1, 2, 3)
        self.assert_refuses(ToolImageBody, {}, "quarter_turns", -1, 4, "1", None)
        self.assert_fields(
            ImagesToPdfOptionsBody,
            ["images"],
            {
                "page_size": PageSize.A4,
                "orientation": PageOrientation.PORTRAIT,
                "margin": PageMargin.SMALL,
            },
        )
        self.assert_accepts(ImagesToPdfOptionsBody, {}, "images", [{}], [{}] * 100)
        self.assert_refuses(ImagesToPdfOptionsBody, {}, "images", [], [{}] * 101)
        for field in ("page_size", "orientation", "margin"):
            self.assert_refuses(ImagesToPdfOptionsBody, base, field, "", "a5", None)

    def test_to_domain(self) -> None:
        """One sent file for each entry."""
        body = ImagesToPdfOptionsBody.model_validate(
            {
                "page_size": "legal",
                "orientation": "landscape",
                "margin": "none",
                "images": [{"quarter_turns": 2}, {}],
            }
        )

        self.assertEqual(
            body.to_domain(),
            ToolRequest(
                ImagesToPdf(
                    PageSize.LEGAL, PageOrientation.LANDSCAPE, PageMargin.NONE, (2, 0)
                ),
                (None, None),
            ),
        )
