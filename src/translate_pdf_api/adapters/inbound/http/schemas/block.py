"""Bodies about the text blocks of a run and their edits."""

import unicodedata
from typing import Annotated, Self
from uuid import UUID

from pydantic import AfterValidator, Field

from .....domain.text_block import MAX_EDIT_LENGTH, BoundingBox, TextBlock
from .base import Schema
from .run import Pages

# Line breaks are part of the text. Other control characters are not.
_LINE_BREAKS = {"\n", "\r"}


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

    @classmethod
    def from_domain(cls, block: TextBlock) -> Self:
        """Describe a block."""
        return cls(
            id=block.id,
            page=block.page,
            order=block.order,
            source_text=block.source_text,
            translated_text=block.translated_text,
            edited=block.edited,
            bbox=BoundingBoxBody.from_domain(block.bbox),
        )


class BlockEditBody(Schema):
    """The new translation of a block."""

    translated_text: Annotated[
        str,
        # Not only spaces.
        Field(min_length=1, max_length=MAX_EDIT_LENGTH, pattern=r"\S"),
        AfterValidator(_reject_control_characters),
    ]


class RenderBody(Schema):
    """Which pages to render again."""

    pages: Pages | None = None

    def to_domain(self) -> tuple[int, ...] | None:
        """Return the pages in order, or None for every page."""
        return None if self.pages is None else tuple(sorted(self.pages))
