"""Text extractions, as the user who starts them sees them."""

from uuid import UUID

from ..domain.file import StorageQuota
from ..domain.llm import LlmStep, LlmStepSettings
from ..domain.run import MAX_ACTIVE_RUNS, OcrEngine
from ..domain.text_extraction import (
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)
from .glossary import Glossary
from .llm import LlmConfiguration
from .ports import FileStore, Messenger, TextExtractionStore


class TextExtractions:
    """Start, follow, cancel and delete text extractions, and fetch their texts."""

    def __init__(
        self,
        store: TextExtractionStore,
        files: FileStore,
        llm: LlmConfiguration,
        glossary: Glossary,
        messenger: Messenger,
        quota: StorageQuota,
    ) -> None:
        self._store = store
        self._files = files
        self._llm = llm
        self._glossary = glossary
        self._messenger = messenger
        self._quota = quota

    def start(
        self, user_id: UUID, file_id: UUID, options: TextExtractionOptions
    ) -> tuple[TextExtraction, bool]:
        """Return a queued extraction, or the unfinished same one, and if it is new."""
        file = self._files.get_file(user_id, file_id)
        self._glossary.check_language("language", options.language)
        file.check_pages(options.pages)
        extraction, is_new = self._store.create_extraction(
            user_id,
            file_id,
            options,
            self._ocr_model(user_id, options.ocr_engine),
            MAX_ACTIVE_RUNS,
            self._quota,
        )
        if is_new:
            self._messenger.events_saved()
        return extraction, is_new

    def list_extractions(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[TextExtraction]:
        """Return the user's extractions, newest first."""
        return self._store.list_extractions(user_id, file_id, limit, before)

    def get(self, user_id: UUID, extraction_id: UUID) -> TextExtraction:
        """Return one of the user's extractions."""
        return self._store.get_extraction(user_id, extraction_id)

    def cancel(self, user_id: UUID, extraction_id: UUID) -> TextExtraction:
        """Cancel an extraction, at once when it is still queued."""
        extraction = self._store.request_cancel(user_id, extraction_id)
        if extraction.finished_at is None:
            self._messenger.cancel_requested(extraction_id)
        else:
            self._messenger.events_saved()
        return extraction

    def delete(self, user_id: UUID, extraction_id: UUID) -> None:
        """Delete a finished extraction and its text."""
        self._store.delete_extraction(user_id, extraction_id)

    def pages(
        self, user_id: UUID, extraction_id: UUID, after: int, limit: int
    ) -> list[ExtractedPage]:
        """Return the texts of a completed extraction that follow a page number."""
        return self._store.list_pages(user_id, extraction_id, after, limit)

    def _ocr_model(self, user_id: UUID, engine: OcrEngine) -> LlmStepSettings | None:
        """Return the saved OCR model, which only one engine needs."""
        if engine is not OcrEngine.LLM_OCR:
            return None
        return self._llm.settings_for_run(user_id, None).for_step(LlmStep.OCR)
