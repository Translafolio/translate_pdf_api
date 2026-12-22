"""Edits of the translated text of a run, and the rendering of its pages again."""

from uuid import UUID

from ..domain.errors import ApplicationError, FieldError, ProblemCode, not_found
from ..domain.file import StorageQuota
from ..domain.run import MAX_ACTIVE_RUNS, Run
from ..domain.text_block import MachineBlock, TextBlock, show_blocks
from .ports import BlockSource, EditableRun, EditStore, Messenger, RunStore


class TextEditing:
    """Read a run's text blocks, replace their translation and render them again.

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
        return show_blocks(run_id, blocks, self._edits.load_edits(user_id, run_id))

    def save(
        self, user_id: UUID, run_id: UUID, page: int, block_id: UUID, text: str
    ) -> TextBlock:
        """Replace a block's translation. Its machine translation removes the edit."""
        block = self._find(user_id, run_id, page, block_id)
        if text == block.translated_text:
            self._edits.delete_edit(user_id, run_id, block_id)
            return show_blocks(run_id, [block], {})[0]
        self._edits.save_edit(user_id, run_id, block_id, text)
        return show_blocks(run_id, [block], {block_id: text})[0]

    def revert(
        self, user_id: UUID, run_id: UUID, page: int, block_id: UUID
    ) -> TextBlock:
        """Go back to a block's machine translation."""
        block = self._find(user_id, run_id, page, block_id)
        self._edits.delete_edit(user_id, run_id, block_id)
        return show_blocks(run_id, [block], {})[0]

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
    ) -> MachineBlock:
        """Return the block with this ID on the page, in its machine version."""
        for block in self._page(user_id, run_id, page):
            if block.id_in(run_id) == block_id:
                return block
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
