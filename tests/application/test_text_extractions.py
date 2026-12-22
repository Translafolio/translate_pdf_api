"""Starting, reading and canceling text extractions."""

import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.glossary import Glossary
from translate_pdf_api.application.llm import LlmConfiguration
from translate_pdf_api.application.ports import (
    FileStore,
    Messenger,
    TextExtractionStore,
)
from translate_pdf_api.application.text_extractions import TextExtractions
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota, StoredFile
from translate_pdf_api.domain.llm import LlmSettings, LlmStepSettings
from translate_pdf_api.domain.run import MAX_ACTIVE_RUNS, OcrEngine, RunStatus
from translate_pdf_api.domain.text_extraction import TextExtractionOptions

from ..support.factories import NOW, text_extraction


class TextExtractionsTest(unittest.TestCase):
    """A user with a file of three pages."""

    def setUp(self) -> None:
        """Replace everything outside the use case."""
        self.store = Mock(spec=TextExtractionStore)
        self.files = Mock(spec=FileStore)
        self.llm = Mock(spec=LlmConfiguration)
        self.glossary = Mock(spec=Glossary)
        self.messenger = Mock(spec=Messenger)
        self.quota = StorageQuota(100)
        self.extractions = TextExtractions(
            self.store,
            self.files,
            self.llm,
            self.glossary,
            self.messenger,
            self.quota,
        )
        self.user_id = uuid7()
        self.file = StoredFile(uuid7(), "a.pdf", 10, 3, NOW)
        self.files.get_file.return_value = self.file
        self.queued = text_extraction()
        self.store.create_extraction.return_value = (self.queued, True)

    def test_start(self) -> None:
        """The language is checked, and no model settings are needed."""
        options = TextExtractionOptions("eng", pages=(1, 3))

        result = self.extractions.start(self.user_id, self.file.id, options)

        self.assertEqual(result, (self.queued, True))
        self.files.get_file.assert_called_once_with(self.user_id, self.file.id)
        self.glossary.check_language.assert_called_once_with("language", "eng")
        self.llm.settings_for_run.assert_not_called()
        self.store.create_extraction.assert_called_once_with(
            self.user_id, self.file.id, options, None, MAX_ACTIVE_RUNS, self.quota
        )
        self.messenger.events_saved.assert_called_once_with()

    def test_start_with_a_model(self) -> None:
        """Only the saved model of the OCR step goes with the extraction."""
        default, ocr = LlmStepSettings(uuid7(), "a"), LlmStepSettings(uuid7(), "b")
        options = TextExtractionOptions("eng", ocr_engine=OcrEngine.LLM_OCR)
        for settings, expected in (
            (LlmSettings(default, ocr=ocr), ocr),
            (LlmSettings(default, translation=ocr), default),
        ):
            with self.subTest(model=expected.model):
                self.llm.settings_for_run.return_value = settings

                self.extractions.start(self.user_id, self.file.id, options)

                self.llm.settings_for_run.assert_called_with(self.user_id, None)
                self.assertEqual(
                    self.store.create_extraction.call_args.args[3], expected
                )

    def test_start_without_the_settings_it_needs(self) -> None:
        """Nothing is queued."""
        self.llm.settings_for_run.side_effect = ApplicationError(
            ProblemCode.LLM_SETTINGS_REQUIRED, "Choose"
        )
        options = TextExtractionOptions("eng", ocr_engine=OcrEngine.LLM_OCR)

        with self.assertRaises(ApplicationError):
            self.extractions.start(self.user_id, self.file.id, options)

        self.store.create_extraction.assert_not_called()

    def test_start_again(self) -> None:
        """An unfinished extraction is returned, and nothing is sent."""
        self.store.create_extraction.return_value = (self.queued, False)

        self.extractions.start(
            self.user_id, self.file.id, TextExtractionOptions("eng")
        )

        self.messenger.events_saved.assert_not_called()

    def test_page_out_of_range(self) -> None:
        """No page beyond the last one."""
        options = TextExtractionOptions("eng", pages=(1, 4))

        with self.assertRaises(ApplicationError) as caught:
            self.extractions.start(self.user_id, self.file.id, options)

        self.assertEqual(caught.exception.code, ProblemCode.PAGE_OUT_OF_RANGE)
        self.store.create_extraction.assert_not_called()

    def test_reads(self) -> None:
        """All pass the user on to the store."""
        extraction_id, file_id, before = uuid7(), uuid7(), uuid7()

        self.assertIs(
            self.extractions.list_extractions(self.user_id, file_id, 5, before),
            self.store.list_extractions.return_value,
        )
        self.assertIs(
            self.extractions.get(self.user_id, extraction_id),
            self.store.get_extraction.return_value,
        )
        self.assertIs(
            self.extractions.pages(self.user_id, extraction_id, 2, 5),
            self.store.list_pages.return_value,
        )

        self.store.list_extractions.assert_called_once_with(
            self.user_id, file_id, 5, before
        )
        self.store.get_extraction.assert_called_once_with(self.user_id, extraction_id)
        self.store.list_pages.assert_called_once_with(
            self.user_id, extraction_id, 2, 5
        )

    def test_delete(self) -> None:
        """The store decides whether it can go, and no event is left to send."""
        extraction_id = uuid7()

        self.extractions.delete(self.user_id, extraction_id)

        self.store.delete_extraction.assert_called_once_with(
            self.user_id, extraction_id
        )
        self.messenger.events_saved.assert_not_called()

    def test_cancel(self) -> None:
        """A running one is told to stop; a queued one is already over."""
        running = text_extraction(RunStatus.RUNNING)
        self.store.request_cancel.return_value = running

        self.assertIs(self.extractions.cancel(self.user_id, running.id), running)
        self.messenger.cancel_requested.assert_called_once_with(running.id)
        self.messenger.events_saved.assert_not_called()

        self.store.request_cancel.return_value = text_extraction(
            RunStatus.CANCELED, finished=True
        )
        self.extractions.cancel(self.user_id, running.id)

        self.messenger.events_saved.assert_called_once_with()
