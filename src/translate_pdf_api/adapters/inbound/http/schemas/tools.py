"""The `options` part of a request for a tool."""

from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StrictInt, model_validator

from .....domain.tools import (
    MAX_IMAGES,
    MAX_MERGED_PDFS,
    MAX_RANGES,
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
from .base import Schema
from .run import Pages

_MAX_PAGES = 1500

type _PageNumber = Annotated[StrictInt, Field(ge=1, le=_MAX_PAGES)]


class ToolInputBody(Schema):
    """A stored file, or null for the next file of the request."""

    file_id: UUID | None


class MergeOptionsBody(Schema):
    """The PDFs to join, in order."""

    inputs: Annotated[
        list[ToolInputBody], Field(min_length=2, max_length=MAX_MERGED_PDFS)
    ]

    def to_domain(self) -> ToolRequest:
        """Build the request."""
        return ToolRequest(MergePdfs(), tuple(item.file_id for item in self.inputs))


class PageRangeBody(Schema):
    """Consecutive pages, both ends included."""

    first: _PageNumber
    last: _PageNumber

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.last < self.first:
            raise ValueError("The last page can't be before the first")
        return self


class SplitOptionsBody(Schema):
    """The PDF to cut, and where."""

    input: ToolInputBody
    ranges: Annotated[list[PageRangeBody], Field(min_length=1, max_length=MAX_RANGES)]

    def to_domain(self) -> ToolRequest:
        """Build the request."""
        ranges = tuple(PageRange(item.first, item.last) for item in self.ranges)
        return ToolRequest(SplitPdf(ranges), (self.input.file_id,))


class CompressOptionsBody(Schema):
    """The PDF to make smaller, and by how much."""

    input: ToolInputBody
    level: Compression = Compression.MEDIUM

    def to_domain(self) -> ToolRequest:
        """Build the request."""
        return ToolRequest(CompressPdf(self.level), (self.input.file_id,))


class RotateOptionsBody(Schema):
    """The PDF and which of its pages to turn."""

    input: ToolInputBody
    quarter_turns: Annotated[StrictInt, Field(ge=1, le=3)]
    pages: Pages | None = None

    def to_domain(self) -> ToolRequest:
        """Build the request."""
        pages = None if self.pages is None else tuple(self.pages)
        return ToolRequest(RotatePdf(self.quarter_turns, pages), (self.input.file_id,))


class ArrangeOptionsBody(Schema):
    """The PDF and the pages to keep, in their new order."""

    input: ToolInputBody
    pages: Pages

    def to_domain(self) -> ToolRequest:
        """Build the request."""
        return ToolRequest(ArrangePdf(tuple(self.pages)), (self.input.file_id,))


class ToolImageBody(Schema):
    """How to place one picture."""

    quarter_turns: Annotated[StrictInt, Field(ge=0, le=3)] = 0


class ImagesToPdfOptionsBody(Schema):
    """The new pages, with one entry for each picture of the request."""

    page_size: PageSize = PageSize.A4
    orientation: PageOrientation = PageOrientation.PORTRAIT
    margin: PageMargin = PageMargin.SMALL
    images: Annotated[list[ToolImageBody], Field(min_length=1, max_length=MAX_IMAGES)]

    def to_domain(self) -> ToolRequest:
        """Build the request."""
        tool = ImagesToPdf(
            page_size=self.page_size,
            orientation=self.orientation,
            margin=self.margin,
            quarter_turns=tuple(image.quarter_turns for image in self.images),
        )
        return ToolRequest(tool, (None,) * len(self.images))


type ToolOptionsBody = (
    MergeOptionsBody
    | SplitOptionsBody
    | CompressOptionsBody
    | RotateOptionsBody
    | ArrangeOptionsBody
    | ImagesToPdfOptionsBody
)
