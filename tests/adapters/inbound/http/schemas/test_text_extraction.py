"""Bodies about text extractions."""

from dataclasses import replace
from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.text_extraction import (
    ExtractedPageBody,
    TextExtractionBody,
    TextExtractionOptionsBody,
    TextExtractionPageBody,
)
from translate_pdf_api.domain.llm import LlmStepSettings
from translate_pdf_api.domain.run import (
    DocumentType,
    OcrEngine,
    OcrQuality,
    RunError,
    RunErrorCause,
    RunStatus,
    RunStep,
    RunStepName,
    StepStatus,
)
from translate_pdf_api.domain.text_extraction import (
    ExtractedPage,
    TextExtractionOptions,
)

from .....support.factories import NOW, text_extraction
from .....support.schemas import SchemaTestCase

_OPTIONS = {"language": "eng"}
_NOW = "2026-01-02T03:04:05Z"


class TextExtractionOptionsBodyTest(SchemaTestCase):
    """What can be asked for."""

    def test_fields(self) -> None:
        """Only the language is needed."""
        self.assert_fields(
            TextExtractionOptionsBody,
            ["language"],
            {
                "document_type": DocumentType.DOCUMENT,
                "ocr_engine": OcrEngine.RAPIDOCR,
                "ocr_quality": OcrQuality.MEDIUM,
                "pages": None,
                "no_cache": False,
            },
        )

    def test_limits(self) -> None:
        """Lengths, choices, pages and the strict flag."""
        body = TextExtractionOptionsBody
        self.assert_accepts(body, _OPTIONS, "language", "en", "a" * 35)
        self.assert_accepts(body, _OPTIONS, "pages", None, [1], list(range(1, 1501)))
        for field, values in (
            ("language", ("", "e", "a" * 36, "e\0g", None)),
            ("document_type", ("book", None)),
            ("ocr_engine", ("tesseract",)),
            ("ocr_quality", ("best",)),
            ("pages", ([], [0], [1501], [1, 1], ["1"], list(range(1, 1502)))),
            ("no_cache", (None, 1)),
        ):
            self.assert_refuses(body, _OPTIONS, field, *values)
        # Settings of a translation don't belong here.
        self.assert_refuses(body, _OPTIONS, "target_language", "es")
        self.assert_refuses(body, _OPTIONS, "llm", None)

    def test_both_directions(self) -> None:
        """Pages are sorted, so equal requests are equal."""
        body = TextExtractionOptionsBody.model_validate_json(
            '{"language": "jpn", "document_type": "manga", "ocr_engine": "llm_ocr",'
            ' "ocr_quality": "high", "pages": [3, 1], "no_cache": true}'
        )
        options = TextExtractionOptions(
            "jpn", DocumentType.MANGA, OcrEngine.LLM_OCR, OcrQuality.HIGH, (1, 3), True
        )

        self.assertEqual(body.to_domain(), options)
        self.assertEqual(
            TextExtractionOptionsBody.from_domain(options).to_domain(), options
        )
        self.assertIsNone(TextExtractionOptionsBody(language="eng").to_domain().pages)


class TextExtractionBodyTest(SchemaTestCase):
    """A text extraction as clients see it."""

    def test_queued(self) -> None:
        """No model, no progress and no end yet."""
        extraction = text_extraction()

        self.assertEqual(
            TextExtractionBody.from_domain(extraction).model_dump(mode="json"),
            {
                "id": str(extraction.id),
                "file_id": str(extraction.file_id),
                "status": "queued",
                "options": {
                    "language": "eng",
                    "document_type": "document",
                    "ocr_engine": "rapidocr",
                    "ocr_quality": "medium",
                    "pages": None,
                    "no_cache": False,
                },
                "model": None,
                "completed_pages": 0,
                "cached_pages": 0,
                "total_pages": None,
                "error": None,
                "error_cause": None,
                "provider_diagnostic": None,
                "created_at": _NOW,
                "started_at": None,
                "finished_at": None,
            },
        )

    def test_failed(self) -> None:
        """The model by its name only, the progress and the error."""
        model = LlmStepSettings(uuid7(), "gpt", 100, 10)
        extraction = replace(
            text_extraction(RunStatus.FAILED, finished=True, ocr_model=model),
            reading=RunStep(RunStepName.OCR, StepStatus.FAILED, 3, 2, 5),
            error=RunError.OCR_FAILED,
            error_cause=RunErrorCause.RATE_LIMITED,
            provider_diagnostic={
                "kind": "RateLimitError", "status": 429, "reason": "rate_limit",
                "retry_after": 15, "parameter": None, "code": "rate_limit_exceeded",
            },
            started_at=NOW,
        )

        body = TextExtractionBody.from_domain(extraction)

        self.assertEqual(body.model_dump()["provider_diagnostic"], extraction.provider_diagnostic)
        self.assertEqual(body.model, "gpt")
        self.assertNotIn(str(model.credential_id), body.model_dump_json())
        self.assertEqual(
            (body.completed_pages, body.cached_pages, body.total_pages), (3, 2, 5)
        )
        self.assertEqual(
            (body.error, body.error_cause),
            (RunError.OCR_FAILED, RunErrorCause.RATE_LIMITED),
        )
        self.assertEqual((body.started_at, body.finished_at), (NOW, NOW))

    def test_lists(self) -> None:
        """Extractions with a cursor, and pages with their text."""
        self.assert_fields(TextExtractionPageBody, ["items", "next_cursor"], {})
        self.assertEqual(
            ExtractedPageBody.from_domain(ExtractedPage(2, "text")).model_dump(),
            {"page": 2, "text": "text"},
        )
