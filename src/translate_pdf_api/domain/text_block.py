"""Translated text blocks of a run, and the edits that replace their translation."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TypedDict
from uuid import UUID, uuid5

MAX_EDIT_LENGTH = 10_000
MAX_BOX_COORDINATE = 2_000_000
MIN_BOX_SIZE = 0.01
MIN_FONT_SIZE = 1
MAX_FONT_SIZE = 512


@dataclass(frozen=True)
class BoundingBox:
    """Where a block is on its page, in PDF points from the top left corner."""

    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class MachineBlock:
    """A block as the SDK stored it, with its machine translation."""

    page: int
    order: int
    source_text: str
    translated_text: str
    bbox: BoundingBox

    def id_in(self, run_id: UUID) -> UUID:
        """Return the block's ID, which changes when its text is read differently.

        It is derived within the run, so it tells nothing about other runs or users.
        """
        return uuid5(run_id, f"{self.page}:{self.order}:{self.source_text}")


@dataclass(frozen=True)
class TextBlock:
    """A block as its owner sees it, with an edit when there is one."""

    id: UUID
    page: int
    order: int
    source_text: str
    translated_text: str
    edited: bool
    bbox: BoundingBox
    edit: BlockEdit | None = None
    original_bbox: BoundingBox | None = None
    original_translated_text: str | None = None


class BlockLayoutPatch(TypedDict, total=False):
    """Overrides supplied in an edit, with None resetting the value."""

    bbox: BoundingBox | None
    background_enabled: bool | None
    background_color: str | None
    background_opacity: float | None
    text_opacity: float | None
    font_size: float | None
    show_original: bool | None


@dataclass(frozen=True)
class BlockEdit:
    """A replacement for one machine block or an added box of its own."""

    translated_text: str
    bbox: BoundingBox | None = None
    background_enabled: bool | None = None
    background_color: str | None = None
    background_opacity: float | None = None
    text_opacity: float | None = None
    added_page: int | None = None
    font_size: float | None = None
    show_original: bool | None = None

    def updated(
        self, text: str, layout: BlockLayoutPatch, machine: MachineBlock | None
    ) -> BlockEdit | None:
        """Apply supplied overrides and discard edits equivalent to the machine block."""
        edit = replace(self, translated_text=text, **layout)
        if machine is None:
            return replace(edit, bbox=edit.bbox or self.bbox)
        if edit.bbox == machine.bbox:
            edit = replace(edit, bbox=None)
        return None if edit == BlockEdit(machine.translated_text) else edit


@dataclass(frozen=True)
class EditHistoryEntry:
    """The text replaced by an edit or revert, and when it was replaced."""

    translated_text: str
    replaced_at: datetime


def show_blocks(
    run_id: UUID,
    page: int,
    blocks: Sequence[MachineBlock],
    edits: Mapping[UUID, BlockEdit],
) -> list[TextBlock]:
    """Return the machine blocks with their edits, then any added boxes."""
    shown = [
        show_block(run_id, block, edits.get(block.id_in(run_id))) for block in blocks
    ]
    for block_id, edit in sorted(edits.items()):
        if edit.added_page == page:
            shown.append(show_added_box(block_id, len(shown) + 1, edit))
    return shown


def show_block(run_id: UUID, block: MachineBlock, edit: BlockEdit | None) -> TextBlock:
    """Describe a machine block with its current text and geometry."""
    shown = TextBlock(
        block.id_in(run_id),
        block.page,
        block.order,
        block.source_text,
        block.translated_text,
        False,
        block.bbox,
    )
    if edit is None or edit == BlockEdit(block.translated_text):
        return shown
    return replace(
        shown,
        translated_text=edit.translated_text,
        edited=True,
        bbox=edit.bbox or block.bbox,
        edit=edit,
        original_bbox=block.bbox if edit.bbox is not None else None,
        original_translated_text=(
            block.translated_text
            if edit.translated_text != block.translated_text
            else None
        ),
    )


def show_added_box(block_id: UUID, order: int, edit: BlockEdit) -> TextBlock:
    """Describe a box added by the user."""
    if edit.added_page is None or edit.bbox is None:
        raise ValueError("An added box needs a page and geometry")
    return TextBlock(
        block_id,
        edit.added_page,
        order,
        "",
        edit.translated_text,
        True,
        edit.bbox,
        edit,
    )
