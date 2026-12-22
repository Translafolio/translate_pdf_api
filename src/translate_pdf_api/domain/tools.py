"""Tools that make a new PDF from others or from pictures. Nothing is stored."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

# The largest file that a tool may make.
MAX_RESULT_BYTES = 200 * 1024 * 1024
MAX_MERGED_PDFS = 20
MAX_RANGES = 100
MAX_IMAGES = 100


class Compression(StrEnum):
    """How much smaller a PDF should get, at the cost of its pictures."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class PageSize(StrEnum):
    """Paper size of a new page."""

    A4 = "a4"
    LETTER = "letter"
    LEGAL = "legal"


class PageOrientation(StrEnum):
    """Which side of a new page is the long one."""

    PORTRAIT = "portrait"
    LANDSCAPE = "landscape"


class PageMargin(StrEnum):
    """Empty space around the picture on a new page."""

    NONE = "none"
    SMALL = "small"
    LARGE = "large"


@dataclass(frozen=True)
class PageRange:
    """Consecutive pages, both ends included."""

    first: int
    last: int


@dataclass(frozen=True)
class MergePdfs:
    """Join PDFs into one."""


@dataclass(frozen=True)
class SplitPdf:
    """Cut a PDF into one for each range, packed in a ZIP file."""

    ranges: tuple[PageRange, ...]


@dataclass(frozen=True)
class CompressPdf:
    """Make a PDF smaller."""

    level: Compression


@dataclass(frozen=True)
class RotatePdf:
    """Turn pages clockwise, or every page when none are given."""

    quarter_turns: int
    pages: tuple[int, ...] | None


@dataclass(frozen=True)
class ArrangePdf:
    """Keep only these pages, in this order."""

    pages: tuple[int, ...]


@dataclass(frozen=True)
class ImagesToPdf:
    """Make a page of each picture, turned clockwise by its number of quarters."""

    page_size: PageSize
    orientation: PageOrientation
    margin: PageMargin
    quarter_turns: tuple[int, ...]


type PdfTool = (
    MergePdfs | SplitPdf | CompressPdf | RotatePdf | ArrangePdf | ImagesToPdf
)


@dataclass(frozen=True)
class ToolRequest:
    """A tool and what it works on.

    Each input is one of the user's files, or None for the next file that came with
    the request.
    """

    tool: PdfTool
    inputs: tuple[UUID | None, ...]
