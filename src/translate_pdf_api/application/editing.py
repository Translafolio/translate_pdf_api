"""Text and appearance edits, new boxes, and rendering a run's pages again."""

from uuid import UUID, uuid7

from ..domain.errors import ApplicationError, FieldError, ProblemCode, not_found
from ..domain.file import StorageQuota
from ..domain.run import MAX_ACTIVE_RUNS, Run
from ..domain.text_block import (
    BlockLayoutPatch,
    EditHistoryEntry,
    MachineBlock,
    TextBlock,
    show_added_box,
    show_block,
    show_blocks,
)
from .ports import BlockSource, EditableRun, EditStore, Messenger, RunStore


class TextEditing:
    """Edit a run's text boxes, add others and render the run again.

    Edits belong to the run, never to the SDK's cache, so other runs don't see them.
    """

    def __init__(
        self,
        runs: RunStore,
        edits: EditStore,
        blocks: BlockSource,
        messenger: Messenger,
        quota: StorageQuota,
    ) -> None:
        self._runs = runs
        self._edits = edits
        self._blocks = blocks
        self._messenger = messenger
        self._quota = quota

    def page_blocks(self, user_id: UUID, run_id: UUID, page: int) -> list[TextBlock]:
        """Return the blocks of one page that the run translated, in reading order."""
        blocks = self._page(user_id, run_id, page)
        return show_blocks(
            run_id, page, blocks, self._edits.load_edits(user_id, run_id)
        )

    def create(
        self,
        user_id: UUID,
        run_id: UUID,
        page: int,
        text: str,
        layout: BlockLayoutPatch,
    ) -> TextBlock:
        """Create a text box on a page that the run translated."""
        blocks = self._page(user_id, run_id, page)
        block_id = uuid7()
        edit = self._edits.save_edit(
            user_id, run_id, block_id, text, layout, added_page=page
        )
        edits = self._edits.load_edits(user_id, run_id)
        order = (
            1
            + len(blocks)
            + sum(
                other_id < block_id and other.added_page == page
                for other_id, other in edits.items()
            )
        )
        return show_added_box(block_id, order, edit)

    def save(
        self,
        user_id: UUID,
        run_id: UUID,
        page: int,
        block_id: UUID,
        text: str,
        layout: BlockLayoutPatch,
    ) -> TextBlock:
        """Update a block's text and its supplied appearance overrides."""
        block = self._find(user_id, run_id, page, block_id)
        if isinstance(block, MachineBlock):
            edit = self._edits.save_edit(
                user_id, run_id, block_id, text, layout, machine=block
            )
            return show_block(run_id, block, edit)
        edit = self._edits.save_edit(user_id, run_id, block_id, text, layout)
        return show_added_box(block_id, block.order, edit)

    def revert(
        self, user_id: UUID, run_id: UUID, page: int, block_id: UUID
    ) -> TextBlock:
        """Reset a machine block or remove an added box."""
        block = self._find(user_id, run_id, page, block_id)
        if isinstance(block, MachineBlock):
            self._edits.delete_edit(
                user_id, run_id, block_id, machine_text=block.translated_text
            )
            return show_block(run_id, block, None)
        self._edits.delete_edit(user_id, run_id, block_id)
        return block

    def history(
        self, user_id: UUID, run_id: UUID, page: int, block_id: UUID
    ) -> list[EditHistoryEntry]:
        """Return the block's replaced text, newest first."""
        self._find(user_id, run_id, page, block_id)
        return self._edits.history(user_id, run_id, block_id)

    def render(
        self, user_id: UUID, run_id: UUID, pages: tuple[int, ...] | None
    ) -> Run:
        """Queue the rendering of pages with the run's edits. None renders them all."""
        editable = self._runs.get_editable(user_id, run_id)
        missing = [page for page in pages or () if not editable.has_page(page)]
        if missing:
            raise ApplicationError(
                ProblemCode.PAGE_OUT_OF_RANGE,
                "The run did not translate all of these pages",
                errors=(
                    FieldError(
                        "pages", f"Not translated: {', '.join(map(str, missing[:20]))}"
                    ),
                ),
            )
        run = self._runs.request_render(
            user_id, run_id, pages, MAX_ACTIVE_RUNS, self._quota
        )
        self._messenger.events_saved()
        return run

    def _find(
        self, user_id: UUID, run_id: UUID, page: int, block_id: UUID
    ) -> MachineBlock | TextBlock:
        """Find a machine block in its original form or an added box."""
        blocks = self._page(user_id, run_id, page)
        for block in blocks:
            if block.id_in(run_id) == block_id:
                return block
        edits = self._edits.load_edits(user_id, run_id)
        order = len(blocks)
        for added_id, edit in sorted(edits.items()):
            if edit.added_page == page:
                order += 1
                if added_id == block_id:
                    return show_added_box(block_id, order, edit)
        raise not_found()

    def _page(self, user_id: UUID, run_id: UUID, page: int) -> list[MachineBlock]:
        """Return the machine blocks of a page that the run translated, or raise."""
        run = self._runs.get_editable(user_id, run_id)
        if not run.has_page(page):
            raise not_found()
        return self._machine_blocks(run, page)

    def _machine_blocks(self, run: EditableRun, page: int) -> list[MachineBlock]:
        blocks = self._blocks.load_blocks(run.cache_key, page)
        if blocks is None:
            raise ApplicationError(
                ProblemCode.RESULT_UNAVAILABLE,
                "The translated text is gone; run the file again",
            )
        return blocks
