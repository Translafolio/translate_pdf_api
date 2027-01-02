"""Bodies about the text blocks of a run and their edits."""

import unicodedata
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import AfterValidator, Field

from .....domain.text_block import (
    MAX_BOX_COORDINATE,
    MAX_EDIT_LENGTH,
    MAX_FONT_SIZE,
    MIN_BOX_SIZE,
    MIN_FONT_SIZE,
    BlockEdit,
    BlockLayoutPatch,
    BoundingBox,
    EditHistoryEntry,
    TextBlock,
)
from .base import Schema
from .run import Pages

# Line breaks are part of the text. Other control characters are not.
_LINE_BREAKS = {"\n", "\r"}

type BackgroundColor = Annotated[
    str, Field(min_length=7, max_length=7, pattern=r"^#[0-9A-Fa-f]{6}$")
]
type Opacity = Annotated[float, Field(ge=0, le=1, strict=True)]
type FontSize = Annotated[float, Field(ge=MIN_FONT_SIZE, le=MAX_FONT_SIZE, strict=True)]


def _reject_control_characters(value: str) -> str:
    if any(
        unicodedata.category(character) in {"Cc", "Cs"}
        and character not in _LINE_BREAKS
        for character in value
    ):
        raise ValueError("Control characters other than line breaks are not allowed")
    return value


class BoundingBoxBody(Schema):
    """Where a block is on its page."""

    x: float
    y: float
    width: float
    height: float

    @classmethod
    def from_domain(cls, bbox: BoundingBox) -> Self:
        """Describe a box."""
        return cls(x=bbox.x, y=bbox.y, width=bbox.width, height=bbox.height)


class TextBlockBody(Schema):
    """A translated block."""

    id: UUID
    page: int
    order: int
    source_text: str
    translated_text: str
    edited: bool
    bbox: BoundingBoxBody
    added: bool | None = None
    original_bbox: BoundingBoxBody | None = None
    original_translated_text: str | None = None
    background_enabled: bool | None = None
    background_color: BackgroundColor | None = None
    background_opacity: Opacity | None = None
    text_opacity: Opacity | None = None
    font_size: FontSize | None = None
    show_original: bool | None = None

    @classmethod
    def from_domain(cls, block: TextBlock) -> Self:
        """Describe a block."""
        edit = block.edit or BlockEdit(block.translated_text)
        return cls(
            id=block.id,
            page=block.page,
            order=block.order,
            source_text=block.source_text,
            translated_text=block.translated_text,
            edited=block.edited,
            bbox=BoundingBoxBody.from_domain(block.bbox),
            added=True if edit.added_page is not None else None,
            original_bbox=(
                None
                if block.original_bbox is None
                else BoundingBoxBody.from_domain(block.original_bbox)
            ),
            original_translated_text=block.original_translated_text,
            background_enabled=edit.background_enabled,
            background_color=edit.background_color,
            background_opacity=edit.background_opacity,
            text_opacity=edit.text_opacity,
            font_size=edit.font_size,
            show_original=edit.show_original,
        )


class EditedBoundingBoxBody(Schema):
    """Validated position and dimensions of a box requested by the user."""

    x: Annotated[float, Field(ge=0, le=MAX_BOX_COORDINATE, strict=True)]
    y: Annotated[float, Field(ge=0, le=MAX_BOX_COORDINATE, strict=True)]
    width: Annotated[float, Field(ge=MIN_BOX_SIZE, le=MAX_BOX_COORDINATE, strict=True)]
    height: Annotated[float, Field(ge=MIN_BOX_SIZE, le=MAX_BOX_COORDINATE, strict=True)]

    def to_domain(self) -> BoundingBox:
        """Return the requested box in PDF points."""
        return BoundingBox(self.x, self.y, self.width, self.height)


class BlockEditBody(Schema):
    """The new text and supplied appearance overrides of a block."""

    translated_text: Annotated[
        str,
        # Not only spaces.
        Field(min_length=1, max_length=MAX_EDIT_LENGTH, pattern=r"\S"),
        AfterValidator(_reject_control_characters),
    ]
    bbox: EditedBoundingBoxBody | None = None
    background_enabled: Annotated[bool, Field(strict=True)] | None = None
    background_color: BackgroundColor | None = None
    background_opacity: Opacity | None = None
    text_opacity: Opacity | None = None
    font_size: FontSize | None = None
    show_original: Annotated[bool, Field(strict=True)] | None = None

    def to_layout(self) -> BlockLayoutPatch:
        """Keep omitted fields distinct from explicit resets."""
        fields = self.model_fields_set
        patch: BlockLayoutPatch = {}
        if "bbox" in fields:
            patch["bbox"] = None if self.bbox is None else self.bbox.to_domain()
        if "background_enabled" in fields:
            patch["background_enabled"] = self.background_enabled
        if "background_color" in fields:
            patch["background_color"] = self.background_color
        if "background_opacity" in fields:
            patch["background_opacity"] = self.background_opacity
        if "text_opacity" in fields:
            patch["text_opacity"] = self.text_opacity
        if "font_size" in fields:
            patch["font_size"] = self.font_size
        if "show_original" in fields:
            patch["show_original"] = self.show_original
        return patch


class NewBlockBody(BlockEditBody):
    """An added text box must include its position and dimensions."""

    bbox: EditedBoundingBoxBody = Field()


class BlockEditHistoryBody(Schema):
    """The text replaced by an edit or revert."""

    translated_text: str
    replaced_at: datetime

    @classmethod
    def from_domain(cls, entry: EditHistoryEntry) -> Self:
        """Describe a previous text value."""
        return cls(
            translated_text=entry.translated_text,
            replaced_at=entry.replaced_at,
        )


class RenderBody(Schema):
    """Which pages to render again."""

    pages: Pages | None = None

    def to_domain(self) -> tuple[int, ...] | None:
        """Return the pages in order, or None for every page."""
        return None if self.pages is None else tuple(sorted(self.pages))
