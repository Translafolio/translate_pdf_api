"""Translated text blocks of a run, and the edits that replace their translation."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from uuid import UUID, uuid5

MAX_EDIT_LENGTH = 10_000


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


def show_blocks(
    run_id: UUID, blocks: Iterable[MachineBlock], edits: Mapping[UUID, str]
) -> list[TextBlock]:
    """Return the blocks with the run's edits in place of their translation."""
    shown: list[TextBlock] = []
    for block in blocks:
        block_id = block.id_in(run_id)
        edit = edits.get(block_id)
        shown.append(
            TextBlock(
                id=block_id,
                page=block.page,
                order=block.order,
                source_text=block.source_text,
                translated_text=block.translated_text if edit is None else edit,
                edited=edit is not None,
                bbox=block.bbox,
            )
        )
    return shown


def edited_blocks(
    run_id: UUID, blocks: Iterable[MachineBlock], edits: Mapping[UUID, str]
) -> list[MachineBlock]:
    """Return the blocks that have an edit, with its text as their translation.

    Edits of blocks that are read differently by now match no block and are left out.
    """
    return [
        replace(block, translated_text=edits[block_id])
        for block in blocks
        if (block_id := block.id_in(run_id)) in edits
    ]
