"""Starting, reading and canceling runs."""

import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.glossary import Glossary
from translate_pdf_api.application.llm import LlmConfiguration
from translate_pdf_api.application.ports import (
    FileStore,
    FinishedResult,
    Messenger,
    ResultStore,
    RunStore,
)
from translate_pdf_api.application.runs import Runs
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import Download, StoredFile
from translate_pdf_api.domain.run import MAX_ACTIVE_RUNS, RunOptions, RunStatus

from ..support.factories import NOW, run


class RunsTest(unittest.TestCase):
    """A user with a file of three pages."""

    def setUp(self) -> None:
        """Replace everything outside the use case."""
        self.store = Mock(spec=RunStore)
        self.files = Mock(spec=FileStore)
        self.results = Mock(spec=ResultStore)
        self.llm = Mock(spec=LlmConfiguration)
        self.glossary = Mock(spec=Glossary)
        self.messenger = Mock(spec=Messenger)
        self.runs = Runs(
            self.store,
            self.files,
            self.results,
            self.llm,
            self.glossary,
            self.messenger,
        )
        self.user_id = uuid7()
        self.file = StoredFile(uuid7(), "a.pdf", 10, 3, NOW)
        self.files.get_file.return_value = self.file

    def test_start(self) -> None:
        """Languages and models are checked, and new events are sent."""
        options = RunOptions("eng", "es-MX", pages=(1, 3))
        queued = run()
        self.store.create_run.return_value = (queued, True)

        result = self.runs.start(self.user_id, self.file.id, options, None)

        self.assertEqual(result, (queued, True))
        self.llm.settings_for_run.assert_called_once_with(self.user_id, None)
        self.store.create_run.assert_called_once_with(
            self.user_id,
            self.file.id,
            options,
            self.llm.settings_for_run.return_value,
            MAX_ACTIVE_RUNS,
        )
        self.assertEqual(
            [call.args for call in self.glossary.check_language.call_args_list],
            [("source_language", "eng"), ("target_language", "es-MX")],
        )
        self.messenger.events_saved.assert_called_once_with()

    def test_start_again(self) -> None:
        """An unfinished run is returned, and nothing is sent."""
        self.store.create_run.return_value = (run(), False)

        self.runs.start(self.user_id, self.file.id, RunOptions("eng", "es-MX"), None)

        self.messenger.events_saved.assert_not_called()

    def test_page_out_of_range(self) -> None:
        """No page beyond the last one."""
        options = RunOptions("eng", "es-MX", pages=(1, 4))

        with self.assertRaises(ApplicationError) as caught:
            self.runs.start(self.user_id, self.file.id, options, None)

        self.assertEqual(caught.exception.code, ProblemCode.PAGE_OUT_OF_RANGE)
        self.assertEqual(caught.exception.errors[0].message, "The PDF has 3 pages")
        self.store.create_run.assert_not_called()

    def test_reads(self) -> None:
        """All pass the user on to the store."""
        run_id, file_id, before = uuid7(), uuid7(), uuid7()

        self.assertIs(
            self.runs.list_runs(self.user_id, file_id, 5, before),
            self.store.list_runs.return_value,
        )
        self.assertIs(
            self.runs.get(self.user_id, run_id), self.store.get_run.return_value
        )
        self.assertIs(
            self.runs.events(self.user_id, run_id, 2, 5),
            self.store.list_events.return_value,
        )

        self.store.list_runs.assert_called_once_with(self.user_id, file_id, 5, before)
        self.store.get_run.assert_called_once_with(self.user_id, run_id)
        self.store.list_events.assert_called_once_with(self.user_id, run_id, 2, 5)

    def test_latest_runs(self) -> None:
        """All files are looked up at once."""
        file_ids = [uuid7(), uuid7()]

        self.assertIs(
            self.runs.latest_runs(self.user_id, file_ids),
            self.store.latest_runs.return_value,
        )
        self.store.latest_runs.assert_called_once_with(self.user_id, file_ids)

    def test_latest_runs_of_no_files(self) -> None:
        """An empty page needs no query."""
        self.assertEqual(self.runs.latest_runs(self.user_id, []), {})
        self.store.latest_runs.assert_not_called()

    def test_translated_pages(self) -> None:
        """All files are looked up at once, and an empty page needs no query."""
        file_ids = [uuid7(), uuid7()]

        self.assertEqual(self.runs.translated_pages(self.user_id, []), {})
        self.assertIs(
            self.runs.translated_pages(self.user_id, file_ids),
            self.store.translated_pages.return_value,
        )
        self.store.translated_pages.assert_called_once_with(self.user_id, file_ids)

    def test_cancel(self) -> None:
        """A running one is told to stop; a queued one is already over."""
        running = run(RunStatus.RUNNING)
        self.store.request_cancel.return_value = running

        self.assertIs(self.runs.cancel(self.user_id, running.id), running)
        self.messenger.cancel_requested.assert_called_once_with(running.id)
        self.messenger.events_saved.assert_not_called()

        self.store.request_cancel.return_value = run(
            RunStatus.CANCELED, finished=True
        )
        self.runs.cancel(self.user_id, running.id)

        self.messenger.events_saved.assert_called_once_with()

    def test_result(self) -> None:
        """The PDF is named after the file and the language."""
        self.store.get_result.return_value = FinishedResult(
            "vol.1.pdf", "es-MX", b"key", None
        )
        self.results.load_pdf.return_value = b"%PDF"

        result = self.runs.result(self.user_id, uuid7())

        self.assertEqual(result, Download("vol.1.es-MX.pdf", b"%PDF"))
        self.results.load_pdf.assert_called_once_with(b"key")

    def test_result_gone(self) -> None:
        """Without a key or a PDF, the file has to be run again."""
        self.results.load_pdf.return_value = None
        for key in (None, b"key"):
            with self.subTest(key=key):
                self.store.get_result.return_value = FinishedResult(
                    "a", "es-MX", key, None
                )
                with self.assertRaises(ApplicationError) as caught:
                    self.runs.result(self.user_id, uuid7())
                self.assertEqual(
                    caught.exception.code, ProblemCode.RESULT_UNAVAILABLE
                )
