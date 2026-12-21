"""Edits of a run's translated text, and rendering its pages again."""

import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.editing import TextEditing
from translate_pdf_api.application.ports import (
    BlockSource,
    EditableRun,
    EditStore,
    Messenger,
    RunStore,
)
from translate_pdf_api.domain.errors import ApplicationError, FieldError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota
from translate_pdf_api.domain.run import MAX_ACTIVE_RUNS
from translate_pdf_api.domain.text_block import BoundingBox, MachineBlock, TextBlock

from ..support.factories import run

_BOX = BoundingBox(1.0, 2.0, 3.0, 4.0)
_HELLO = MachineBlock(2, 1, "Hello", "Hola", _BOX)
_BYE = MachineBlock(2, 2, "Bye", "Adiós", _BOX)
_QUOTA = StorageQuota(100)


class TextEditingTest(unittest.TestCase):
    """A completed run of pages 2 and 3 of a file of three pages."""

    def setUp(self) -> None:
        """Replace everything outside the use case."""
        self.runs = Mock(spec=RunStore)
        self.runs.get_editable.return_value = EditableRun(b"key", (2, 3), 3)
        self.edits = Mock(spec=EditStore)
        self.edits.load_edits.return_value = {}
        self.blocks = Mock(spec=BlockSource)
        self.blocks.load_blocks.return_value = [_HELLO, _BYE]
        self.messenger = Mock(spec=Messenger)
        self.editing = TextEditing(
            self.runs, self.edits, self.blocks, self.messenger, _QUOTA
        )
        self.user_id = uuid7()
        self.run_id = uuid7()
        self.bye_id = _BYE.id_in(self.run_id)

    def _shown(self, block: MachineBlock, text: str, *, edited: bool) -> TextBlock:
        return TextBlock(
            block.id_in(self.run_id),
            block.page,
            block.order,
            block.source_text,
            text,
            edited,
            _BOX,
        )

    def assert_refused(self, code: ProblemCode, call: object, *values: object) -> None:
        """Check that a call raises with a code."""
        if not callable(call):
            self.fail("Not a call")
        with self.assertRaises(ApplicationError) as caught:
            call(*values)
        self.assertEqual(caught.exception.code, code)

    def test_page_blocks(self) -> None:
        """The page's blocks with the run's edits."""
        self.edits.load_edits.return_value = {self.bye_id: "Chao"}

        blocks = self.editing.page_blocks(self.user_id, self.run_id, 2)

        self.assertEqual(
            blocks,
            [
                self._shown(_HELLO, "Hola", edited=False),
                self._shown(_BYE, "Chao", edited=True),
            ],
        )
        self.runs.get_editable.assert_called_once_with(self.user_id, self.run_id)
        self.blocks.load_blocks.assert_called_once_with(b"key", 2)
        self.edits.load_edits.assert_called_once_with(self.user_id, self.run_id)

    def test_page_not_translated(self) -> None:
        """Pages the run left out, or beyond the file, are not found."""
        for page in (1, 4):
            with self.subTest(page=page):
                self.assert_refused(
                    ProblemCode.NOT_FOUND,
                    self.editing.page_blocks,
                    self.user_id,
                    self.run_id,
                    page,
                )
        self.blocks.load_blocks.assert_not_called()

    def test_text_gone(self) -> None:
        """Without the SDK's data, the file has to be run again."""
        self.blocks.load_blocks.return_value = None

        self.assert_refused(
            ProblemCode.RESULT_UNAVAILABLE,
            self.editing.page_blocks,
            self.user_id,
            self.run_id,
            2,
        )

    def test_save(self) -> None:
        """The edit is kept and shown."""
        block = self.editing.save(self.user_id, self.run_id, 2, self.bye_id, "Chao")

        self.assertEqual(block, self._shown(_BYE, "Chao", edited=True))
        self.edits.save_edit.assert_called_once_with(
            self.user_id, self.run_id, self.bye_id, "Chao"
        )

    def test_save_the_machine_translation(self) -> None:
        """That is no edit, so the edit goes away."""
        block = self.editing.save(self.user_id, self.run_id, 2, self.bye_id, "Adiós")

        self.assertEqual(block, self._shown(_BYE, "Adiós", edited=False))
        self.edits.delete_edit.assert_called_once_with(
            self.user_id, self.run_id, self.bye_id
        )
        self.edits.save_edit.assert_not_called()

    def test_revert(self) -> None:
        """The machine translation is back."""
        block = self.editing.revert(self.user_id, self.run_id, 2, self.bye_id)

        self.assertEqual(block, self._shown(_BYE, "Adiós", edited=False))
        self.edits.delete_edit.assert_called_once_with(
            self.user_id, self.run_id, self.bye_id
        )

    def test_unknown_block(self) -> None:
        """Another page's block, or one read differently by now, is not found."""
        for call, values in (
            (self.editing.save, (3, self.bye_id, "Chao")),
            (self.editing.save, (2, uuid7(), "Chao")),
            (self.editing.revert, (2, uuid7())),
        ):
            with self.subTest(call=call.__name__, values=values):
                self.blocks.load_blocks.return_value = (
                    [] if values[0] == 3 else [_HELLO, _BYE]
                )
                self.assert_refused(
                    ProblemCode.NOT_FOUND, call, self.user_id, self.run_id, *values
                )
        self.edits.save_edit.assert_not_called()
        self.edits.delete_edit.assert_not_called()

    def test_render(self) -> None:
        """Chosen pages, or all, are queued and sent."""
        queued = run(rendering=True)
        self.runs.request_render.return_value = queued

        for pages in ((2, 3), None):
            with self.subTest(pages=pages):
                self.assertEqual(
                    self.editing.render(self.user_id, self.run_id, pages), queued
                )
                self.runs.request_render.assert_called_with(
                    self.user_id, self.run_id, pages, MAX_ACTIVE_RUNS, _QUOTA
                )
        self.assertEqual(self.messenger.events_saved.call_count, 2)

    def test_render_pages_not_translated(self) -> None:
        """Every page the run left out is named, and nothing is queued."""
        with self.assertRaises(ApplicationError) as caught:
            self.editing.render(self.user_id, self.run_id, (1, 2, 4))

        self.assertEqual(caught.exception.code, ProblemCode.PAGE_OUT_OF_RANGE)
        self.assertEqual(
            caught.exception.errors, (FieldError("pages", "Not translated: 1, 4"),)
        )
        self.runs.request_render.assert_not_called()
        self.messenger.events_saved.assert_not_called()
