"""Bodies about runs and events."""

from dataclasses import replace

from translate_pdf_api.adapters.inbound.http.schemas.run import (
    RunBody,
    RunEventBody,
    RunOptionsBody,
    RunPageBody,
    RunStepBody,
)
from translate_pdf_api.adapters.inbound.http.schemas.token_usage import TokenUsageBody
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.run import (
    DocumentType,
    EventDetails,
    OcrEngine,
    OcrQuality,
    RunError,
    RunErrorCause,
    RunEvent,
    RunEventType,
    RunOptions,
    RunStatus,
    RunStep,
    RunStepName,
    StepStatus,
)
from translate_pdf_api.domain.token_usage import TokenCounts, TokenUsage

from .....support.factories import NOW, run
from .....support.schemas import SchemaTestCase

_OPTIONS = {"source_language": "eng", "target_language": "es"}


class RunOptionsBodyTest(SchemaTestCase):
    """What a run can be asked to do."""

    def test_fields(self) -> None:
        """Only the languages are needed."""
        self.assert_fields(
            RunOptionsBody,
            ["source_language", "target_language"],
            {
                "document_type": DocumentType.MANGA,
                "ocr_engine": OcrEngine.RAPIDOCR,
                "ocr_quality": OcrQuality.MEDIUM,
                "pages": None,
                "no_cache": False,
                "llm": None,
            },
        )

    def test_pages(self) -> None:
        """1 to 1500 different pages from 1 to 1500."""
        body = RunOptionsBody
        self.assert_accepts(
            body, _OPTIONS, "pages", None, [1], list(range(1, 1501))
        )
        self.assert_refuses(
            body,
            _OPTIONS,
            "pages",
            [],
            [0],
            [1501],
            [1, 1],
            list(range(1, 1502)),
            ["1"],
            [1.5],
            [True],
        )

    def test_other_limits(self) -> None:
        """Choices, names and the strict flag."""
        body = RunOptionsBody
        self.assert_refuses(body, _OPTIONS, "document_type", "book")
        self.assert_refuses(body, _OPTIONS, "ocr_engine", "tesseract")
        self.assert_refuses(body, _OPTIONS, "ocr_quality", "best")
        self.assert_refuses(body, _OPTIONS, "no_cache", None)
        with self.assertRaises(ValueError):
            body.model_validate(_OPTIONS | {"no_cache": 1})

    def test_to_domain(self) -> None:
        """Pages are sorted, so equal requests are equal."""
        body = RunOptionsBody.model_validate_json(
            '{"source_language": "jpn", "target_language": "es",'
            ' "document_type": "document", "ocr_engine": "pymupdf",'
            ' "ocr_quality": "high", "pages": [3, 1],'
            ' "no_cache": true}'
        )

        self.assertEqual(
            body.to_domain(),
            RunOptions(
                "jpn",
                "es",
                DocumentType.DOCUMENT,
                OcrEngine.PYMUPDF,
                OcrQuality.HIGH,
                (1, 3),
                True,
            ),
        )


class RunBodyTest(SchemaTestCase):
    """A run as clients see it."""

    def test_fields(self) -> None:
        """No SDK IDs or cache keys."""
        self.assert_fields(
            RunBody,
            [
                "id",
                "file_id",
                "status",
                "rendering",
                "options",
                "steps",
                "token_usage",
                "cache_hit",
                "error",
                "error_cause",
                "provider_diagnostic",
                "created_at",
                "started_at",
                "finished_at",
            ],
            {},
        )
        self.assert_fields(
            RunStepBody,
            ["name", "status", "completed_pages", "cached_pages", "total_pages"],
            {},
        )
        self.assert_fields(RunPageBody, ["items", "next_cursor"], {})

    def test_from_domain(self) -> None:
        """Every field, with the options and models."""
        options = RunOptions("eng", "es", pages=(1, 2), no_cache=True)
        usage = TokenUsage(
            LlmStep.OCR, LlmProvider.GEMINI, "model", TokenCounts(1, 2, 3, 0)
        )
        steps = (RunStep(RunStepName.OCR, StepStatus.FAILED, 1, 2, 3),)
        value = replace(
            run(RunStatus.FAILED, finished=True, rendering=True),
            options=options,
            steps=steps,
            cache_hit=False,
            error=RunError.OCR_FAILED,
            error_cause=RunErrorCause.RATE_LIMITED,
            provider_diagnostic={
                "kind": "RateLimitError", "status": 429, "reason": "rate_limit",
                "retry_after": 15, "parameter": None, "code": "rate_limit_exceeded",
            },
            started_at=NOW,
            token_usage=(usage,),
        )

        body = RunBody.from_domain(value)

        self.assertEqual(body.options.to_domain(), options)
        if body.options.llm is None:
            self.fail("The models are missing")
        self.assertEqual(body.options.llm.to_domain(), value.llm)
        self.assertEqual(
            body.model_dump(exclude={"options"}),
            {
                "id": value.id,
                "file_id": value.file_id,
                "status": RunStatus.FAILED,
                "rendering": True,
                "steps": [
                    {
                        "name": RunStepName.OCR,
                        "status": StepStatus.FAILED,
                        "completed_pages": 1,
                        "cached_pages": 2,
                        "total_pages": 3,
                    }
                ],
                "token_usage": [TokenUsageBody.from_domain(usage).model_dump()],
                "cache_hit": False,
                "error": RunError.OCR_FAILED,
                "error_cause": RunErrorCause.RATE_LIMITED,
                "provider_diagnostic": value.provider_diagnostic,
                "created_at": NOW,
                "started_at": NOW,
                "finished_at": NOW,
            },
        )

    def test_without_pages(self) -> None:
        """All pages are shown as null."""
        self.assertIsNone(RunBody.from_domain(run()).options.pages)


class RunEventBodyTest(SchemaTestCase):
    """Something that happened."""

    def test_from_domain(self) -> None:
        """Every field of the event, but not the run it came from."""
        details = EventDetails(
            RunEventType.PAGE_COMPLETED,
            RunStepName.OCR,
            2,
            3,
            1,
            4,
            RunError.OCR_FAILED,
        )
        value = run()

        body = RunEventBody.from_domain(RunEvent(value.id, 5, details, NOW))

        self.assertEqual(
            body.model_dump(),
            {
                name: value
                for name, value in vars(details).items()
                if name != "tokens_so_far"
            }
            | {"sequence": 5, "created_at": NOW},
        )
        self.assert_fields(
            RunEventBody,
            [
                "sequence",
                "type",
                "step",
                "page",
                "completed_pages",
                "cached_pages",
                "total_pages",
                "error",
                "created_at",
            ],
            {},
        )
