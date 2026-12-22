"""What tools are asked to do."""

from uuid import UUID

from translate_pdf_api.domain import tools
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

from ..support.models import ModelTestCase


class ToolModelsTest(ModelTestCase):
    """The contract depends on these."""

    def test_limits(self) -> None:
        """As the contract states them."""
        self.assertEqual(tools.MAX_RESULT_BYTES, 200 * 1024 * 1024)
        self.assertEqual(tools.MAX_MERGED_PDFS, 20)
        self.assertEqual(tools.MAX_RANGES, 100)
        self.assertEqual(tools.MAX_IMAGES, 100)

    def test_choices(self) -> None:
        """Every value of the contract."""
        self.assertEqual(list(Compression), ["low", "medium", "high"])
        self.assertEqual(list(PageSize), ["a4", "letter", "legal"])
        self.assertEqual(list(PageOrientation), ["portrait", "landscape"])
        self.assertEqual(list(PageMargin), ["none", "small", "large"])

    def test_tools(self) -> None:
        """One model for each tool."""
        self.assert_dataclass(MergePdfs, {})
        self.assert_dataclass(PageRange, {"first": int, "last": int})
        self.assert_dataclass(SplitPdf, {"ranges": tuple[PageRange, ...]})
        self.assert_dataclass(CompressPdf, {"level": Compression})
        self.assert_dataclass(
            RotatePdf, {"quarter_turns": int, "pages": tuple[int, ...] | None}
        )
        self.assert_dataclass(ArrangePdf, {"pages": tuple[int, ...]})
        self.assert_dataclass(
            ImagesToPdf,
            {
                "page_size": PageSize,
                "orientation": PageOrientation,
                "margin": PageMargin,
                "quarter_turns": tuple[int, ...],
            },
        )

    def test_request(self) -> None:
        """A tool and its inputs."""
        self.assert_dataclass(
            ToolRequest, {"tool": tools.PdfTool, "inputs": tuple[UUID | None, ...]}
        )
