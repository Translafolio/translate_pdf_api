"""Text extractions and what they read."""

from datetime import datetime
from uuid import UUID

from translate_pdf_api.domain.llm import LlmStepSettings
from translate_pdf_api.domain.run import (
    DocumentType,
    OcrEngine,
    OcrQuality,
    ProviderDiagnostic,
    RunError,
    RunErrorCause,
    RunStatus,
    RunStep,
)
from translate_pdf_api.domain.text_extraction import (
    MAX_PAGE_TEXT_LENGTH,
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)

from ..support.models import ModelTestCase


class TextExtractionModelsTest(ModelTestCase):
    """The shape of the models."""

    def test_options(self) -> None:
        """Only the language is required, and documents are the usual case."""
        self.assert_dataclass(
            TextExtractionOptions,
            {
                "language": str,
                "document_type": DocumentType,
                "ocr_engine": OcrEngine,
                "ocr_quality": OcrQuality,
                "pages": tuple[int, ...] | None,
                "no_cache": bool,
            },
            {
                "document_type": DocumentType.DOCUMENT,
                "ocr_engine": OcrEngine.RAPIDOCR,
                "ocr_quality": OcrQuality.MEDIUM,
                "pages": None,
                "no_cache": False,
            },
        )

    def test_extraction(self) -> None:
        """One step, and a model only for some engines."""
        self.assert_dataclass(
            TextExtraction,
            {
                "id": UUID,
                "file_id": UUID,
                "status": RunStatus,
                "options": TextExtractionOptions,
                "ocr_model": LlmStepSettings | None,
                "reading": RunStep,
                "error": RunError | None,
                "error_cause": RunErrorCause | None,
                "created_at": datetime,
                "started_at": datetime | None,
                "finished_at": datetime | None,
                "provider_diagnostic": ProviderDiagnostic | None,
            },
            {"provider_diagnostic": None},
        )

    def test_page(self) -> None:
        """A page's number in the file and its text, of which a part is kept."""
        self.assertEqual(MAX_PAGE_TEXT_LENGTH, 100_000)
        self.assert_dataclass(ExtractedPage, {"page": int, "text": str})
