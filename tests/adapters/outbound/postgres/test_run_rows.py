"""Runs as rows."""

from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.adapters.outbound.postgres.run_rows import (
    OptionsJson,
    StepSettingsJson,
    event_from_row,
    insert_event,
    llm_from_json,
    llm_to_json,
    options_from_json,
    options_to_json,
    step_from_json,
    step_to_json,
)
from translate_pdf_api.domain.llm import LlmSettings, LlmStepSettings
from translate_pdf_api.domain.run import (
    DocumentType,
    EventDetails,
    OcrEngine,
    OcrQuality,
    RunError,
    RunEventType,
    RunOptions,
    RunStepName,
)

from ....support.models import ModelTestCase


class RunRowsTest(ModelTestCase):
    """Stored JSON must stay readable."""

    def test_json_models(self) -> None:
        """Rows of older runs have exactly these keys."""
        self.assert_fields(
            OptionsJson,
            {
                "source_language": str,
                "target_language": str,
                "document_type": str,
                "ocr_engine": str,
                "ocr_quality": str,
                "pages": list[int] | None,
                "series": str | None,
                "no_cache": bool,
            },
        )
        self.assert_fields(
            StepSettingsJson,
            {
                "credential_id": str,
                "model": str,
                "context_window_tokens": int | None,
                "max_output_tokens": int | None,
            },
        )

    def test_options(self) -> None:
        """Both directions, with and without pages."""
        for options in (
            RunOptions("eng", "es"),
            RunOptions(
                "jpn",
                "es",
                DocumentType.DOCUMENT,
                OcrEngine.LLM_OCR,
                OcrQuality.HIGH,
                (1, 2),
                "S",
                True,
            ),
        ):
            with self.subTest(options=options):
                self.assertEqual(options_from_json(options_to_json(options)), options)

    def test_llm_settings(self) -> None:
        """Only the steps that differ are stored."""
        default = LlmStepSettings(uuid7(), "a", 10, 5)
        settings = LlmSettings(default, layout=LlmStepSettings(uuid7(), "b"))

        stored = llm_to_json(settings)

        self.assertEqual(sorted(stored), ["default", "layout"])
        self.assertEqual(stored["default"]["credential_id"], str(default.credential_id))
        self.assertEqual(llm_from_json(stored), settings)

    def test_step_settings(self) -> None:
        """One model, in both directions."""
        settings = LlmStepSettings(uuid7(), "a", 100, 10)

        stored = step_to_json(settings)

        self.assertEqual(
            stored,
            {
                "credential_id": str(settings.credential_id),
                "model": "a",
                "context_window_tokens": 100,
                "max_output_tokens": 10,
            },
        )
        self.assertEqual(step_from_json(stored), settings)

    def test_event(self) -> None:
        """From a row with all values, and with none."""
        self.assertEqual(
            event_from_row(("step_failed", "ocr", 1, 2, 3, 4, "ocr_failed")),
            EventDetails(
                RunEventType.STEP_FAILED,
                RunStepName.OCR,
                1,
                2,
                3,
                4,
                RunError.OCR_FAILED,
            ),
        )
        self.assertEqual(
            event_from_row(("run_queued", None, None, None, None, None, None)),
            EventDetails(RunEventType.RUN_QUEUED),
        )

    def test_invalid_count(self) -> None:
        """A row with a text where a number belongs."""
        with self.assertRaises(TypeError):
            event_from_row(("run_queued", None, "1", None, None, None, None))

    def test_insert(self) -> None:
        """Every column gets its value."""
        cursor = Mock()
        run_id = uuid7()

        insert_event(
            cursor,
            run_id,
            EventDetails(
                RunEventType.STEP_FAILED,
                RunStepName.OCR,
                1,
                2,
                3,
                4,
                RunError.OCR_FAILED,
            ),
        )

        self.assertEqual(
            cursor.execute.call_args.args[1],
            {
                "run": run_id,
                "type": "step_failed",
                "step": "ocr",
                "page": 1,
                "completed": 2,
                "cached": 3,
                "total": 4,
                "error": "ocr_failed",
            },
        )
