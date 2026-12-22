"""Text extractions as rows."""

from uuid import uuid7

from translate_pdf_api.adapters.outbound.postgres.extraction_rows import (
    ExtractionOptionsJson,
    extraction_options_from_json,
    extraction_options_to_json,
    ocr_model_from_json,
    ocr_model_to_json,
)
from translate_pdf_api.domain.llm import LlmStepSettings
from translate_pdf_api.domain.run import DocumentType, OcrEngine, OcrQuality
from translate_pdf_api.domain.text_extraction import TextExtractionOptions

from ....support.models import ModelTestCase


class ExtractionRowsTest(ModelTestCase):
    """Stored JSON must stay readable."""

    def test_json_model(self) -> None:
        """Rows of older extractions have exactly these keys."""
        self.assert_fields(
            ExtractionOptionsJson,
            {
                "language": str,
                "document_type": str,
                "ocr_engine": str,
                "ocr_quality": str,
                "pages": list[int] | None,
                "no_cache": bool,
            },
        )

    def test_options(self) -> None:
        """Both directions, with and without pages."""
        for options in (
            TextExtractionOptions("eng"),
            TextExtractionOptions(
                "jpn",
                DocumentType.MANGA,
                OcrEngine.LLM_OCR,
                OcrQuality.HIGH,
                (1, 2),
                True,
            ),
        ):
            with self.subTest(options=options):
                stored = extraction_options_to_json(options)
                self.assertEqual(extraction_options_from_json(stored), options)

    def test_model(self) -> None:
        """One step with its credential, or nothing."""
        model = LlmStepSettings(uuid7(), "gpt", 100, 10)

        stored = ocr_model_to_json(model)

        self.assertEqual(
            stored,
            {
                "ocr": {
                    "credential_id": str(model.credential_id),
                    "model": "gpt",
                    "context_window_tokens": 100,
                    "max_output_tokens": 10,
                }
            },
        )
        self.assertEqual(ocr_model_from_json(stored), model)
        self.assertEqual(ocr_model_to_json(None), {})
        self.assertIsNone(ocr_model_from_json({}))
