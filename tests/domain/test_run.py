"""Runs, events and progress."""

from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from translate_pdf_api.domain import run
from translate_pdf_api.domain.llm import LlmSettings
from translate_pdf_api.domain.run import (
    DocumentType,
    EventDetails,
    OcrEngine,
    OcrQuality,
    ProviderDiagnostic,
    Run,
    RunError,
    RunErrorCause,
    RunEvent,
    RunEventType,
    RunKind,
    RunOptions,
    RunStatus,
    RunStep,
    RunStepName,
    StepStatus,
    step_progress,
)
from translate_pdf_api.domain.token_usage import StepTokens, TokenUsage

from ..support.models import ModelTestCase


class RunModelsTest(ModelTestCase):
    """The shape of the models."""

    def test_limits(self) -> None:
        """The timing of runs and their recovery."""
        self.assertEqual(run.MAX_ACTIVE_RUNS, 3)
        self.assertEqual(run.MAX_RUN_ATTEMPTS, 2)
        self.assertEqual(run.RUN_TIME_LIMIT, timedelta(hours=4))
        self.assertEqual(run.HEARTBEAT_INTERVAL, timedelta(seconds=20))
        self.assertEqual(run.WORKER_LOST_AFTER, timedelta(minutes=2))
        self.assertEqual(run.RESEND_JOB_AFTER, timedelta(minutes=10))
        self.assertEqual(run.UNUSED_RESULT_LIFETIME, timedelta(days=90))

    def test_enums(self) -> None:
        """Stored, sent and received under these values."""
        cases: dict[type[StrEnum], list[str]] = {
            DocumentType: ["manga", "document"],
            OcrEngine: ["rapidocr", "llm_ocr", "pymupdf", "pymupdf4llm", "rapidtess"],
            OcrQuality: ["low", "medium_low", "medium", "medium_high", "high"],
            RunKind: ["translation", "text_extraction"],
            RunStatus: ["queued", "running", "completed", "failed", "canceled"],
            RunStepName: ["ocr", "translation", "rendering"],
            StepStatus: ["pending", "running", "completed", "failed", "stopped"],
            RunError: [
                "credential_unavailable",
                "endpoint_not_allowed",
                "ocr_engine_unavailable",
                "ocr_failed",
                "translation_failed",
                "rendering_failed",
                "timed_out",
                "worker_lost",
                "internal_error",
            ],
            RunErrorCause: [
                "provider_auth_failed",
                "model_not_found",
                "rate_limited",
                "provider_unavailable",
                "context_too_long",
                "content_refused",
                "request_rejected",
                "provider_error",
            ],
            RunEventType: [
                "run_queued",
                "run_started",
                "run_retried",
                "cache_hit",
                "step_started",
                "page_completed",
                "step_completed",
                "step_failed",
                "run_completed",
                "run_failed",
                "run_canceled",
            ],
        }
        for enum, values in cases.items():
            with self.subTest(enum=enum.__name__):
                self.assertEqual([member.value for member in enum], values)

    def test_final_states(self) -> None:
        """Everything but waiting and working."""
        self.assertEqual(
            [status.value for status in RunStatus if status.is_final],
            ["completed", "failed", "canceled"],
        )

    def test_options(self) -> None:
        """Only the languages are required."""
        self.assert_dataclass(
            RunOptions,
            {
                "source_language": str,
                "target_language": str,
                "document_type": DocumentType,
                "ocr_engine": OcrEngine,
                "ocr_quality": OcrQuality,
                "pages": tuple[int, ...] | None,
                "no_cache": bool,
            },
            {
                "document_type": DocumentType.MANGA,
                "ocr_engine": OcrEngine.RAPIDOCR,
                "ocr_quality": OcrQuality.MEDIUM,
                "pages": None,
                "no_cache": False,
            },
        )

    def test_events(self) -> None:
        """An event before and after it is saved."""
        self.assert_dataclass(
            EventDetails,
            {
                "type": RunEventType,
                "step": RunStepName | None,
                "page": int | None,
                "completed_pages": int | None,
                "cached_pages": int | None,
                "total_pages": int | None,
                "error": RunError | None,
                "tokens_so_far": tuple[StepTokens, ...],
            },
            {
                "step": None,
                "page": None,
                "completed_pages": None,
                "cached_pages": None,
                "total_pages": None,
                "error": None,
                "tokens_so_far": (),
            },
        )
        self.assert_dataclass(
            RunEvent,
            {
                "run_id": UUID,
                "sequence": int,
                "details": EventDetails,
                "created_at": datetime,
            },
        )

    def test_runs(self) -> None:
        """A run and its steps."""
        self.assert_dataclass(
            RunStep,
            {
                "name": RunStepName,
                "status": StepStatus,
                "completed_pages": int,
                "cached_pages": int,
                "total_pages": int | None,
            },
            {
                "status": StepStatus.PENDING,
                "completed_pages": 0,
                "cached_pages": 0,
                "total_pages": None,
            },
        )
        self.assert_dataclass(
            Run,
            {
                "id": UUID,
                "file_id": UUID,
                "status": RunStatus,
                "rendering": bool,
                "options": RunOptions,
                "llm": LlmSettings,
                "steps": tuple[RunStep, ...],
                "cache_hit": bool | None,
                "error": RunError | None,
                "error_cause": RunErrorCause | None,
                "created_at": datetime,
                "started_at": datetime | None,
                "finished_at": datetime | None,
                "token_usage": tuple[TokenUsage, ...],
                "provider_diagnostic": ProviderDiagnostic | None,
            },
            {"token_usage": (), "provider_diagnostic": None},
        )

    def test_which_events_end_a_run(self) -> None:
        """Exactly the three outcomes."""
        self.assertEqual(
            [type_ for type_ in RunEventType if type_.ends_run],
            [
                RunEventType.RUN_COMPLETED,
                RunEventType.RUN_FAILED,
                RunEventType.RUN_CANCELED,
            ],
        )


class StepProgressTest(ModelTestCase):
    """The state of steps, from their last events."""

    def test_nothing_reported(self) -> None:
        """All steps wait, in their order."""
        self.assertEqual(
            step_progress(RunStatus.QUEUED, {}, None),
            tuple(RunStep(name) for name in RunStepName),
        )

    def test_cache_hit(self) -> None:
        """The work of every step was done before."""
        hit = EventDetails(
            RunEventType.CACHE_HIT, completed_pages=2, cached_pages=2, total_pages=2
        )

        self.assertEqual(
            step_progress(RunStatus.COMPLETED, {}, hit),
            tuple(RunStep(n, StepStatus.COMPLETED, 2, 2, 2) for n in RunStepName),
        )

    def test_rendering_after_a_cache_hit(self) -> None:
        """Pages rendered again report the rendering step, which then counts."""
        hit = EventDetails(
            RunEventType.CACHE_HIT, completed_pages=2, cached_pages=2, total_pages=2
        )
        started = EventDetails(
            RunEventType.STEP_STARTED, RunStepName.RENDERING, total_pages=1
        )

        steps = step_progress(
            RunStatus.RUNNING, {RunStepName.RENDERING: started}, hit
        )

        self.assertEqual(steps[0], RunStep(RunStepName.OCR, StepStatus.COMPLETED, 2, 2, 2))
        self.assertEqual(
            steps[2], RunStep(RunStepName.RENDERING, StepStatus.RUNNING, 0, 0, 1)
        )

    def test_rendering_that_has_not_started(self) -> None:
        """It waits, and stops when it is canceled, whatever was rendered before."""
        hit = EventDetails(
            RunEventType.CACHE_HIT, completed_pages=2, cached_pages=2, total_pages=2
        )
        queued = EventDetails(RunEventType.RUN_QUEUED, RunStepName.RENDERING)
        for status, expected in (
            (RunStatus.QUEUED, StepStatus.PENDING),
            (RunStatus.RUNNING, StepStatus.PENDING),
            (RunStatus.CANCELED, StepStatus.PENDING),
            (RunStatus.COMPLETED, StepStatus.STOPPED),
        ):
            for cache_hit in (None, hit):
                with self.subTest(status=status, cache_hit=cache_hit):
                    steps = step_progress(
                        status, {RunStepName.RENDERING: queued}, cache_hit
                    )
                    self.assertEqual(steps[2], RunStep(RunStepName.RENDERING, expected))

    def test_cache_hit_without_counts(self) -> None:
        """Missing counts are zero."""
        hit = EventDetails(RunEventType.CACHE_HIT)

        steps = step_progress(RunStatus.COMPLETED, {}, hit)

        self.assertEqual(steps[0], RunStep(RunStepName.OCR, StepStatus.COMPLETED))

    def test_states(self) -> None:
        """The last event of a step, and whether the run goes on, decide."""
        cases = (
            (RunEventType.STEP_COMPLETED, RunStatus.RUNNING, StepStatus.COMPLETED),
            (RunEventType.STEP_FAILED, RunStatus.RUNNING, StepStatus.FAILED),
            (RunEventType.PAGE_COMPLETED, RunStatus.RUNNING, StepStatus.RUNNING),
            (RunEventType.PAGE_COMPLETED, RunStatus.CANCELED, StepStatus.STOPPED),
        )
        for type_, status, expected in cases:
            with self.subTest(type=type_, status=status):
                event = EventDetails(
                    type_,
                    RunStepName.TRANSLATION,
                    completed_pages=1,
                    cached_pages=1,
                    total_pages=3,
                )

                steps = step_progress(status, {RunStepName.TRANSLATION: event}, None)

                self.assertEqual(
                    steps[1], RunStep(RunStepName.TRANSLATION, expected, 1, 1, 3)
                )

    def test_event_without_counts(self) -> None:
        """A step that just started has done nothing."""
        event = EventDetails(RunEventType.STEP_STARTED, RunStepName.OCR)

        steps = step_progress(RunStatus.RUNNING, {RunStepName.OCR: event}, None)

        self.assertEqual(steps[0], RunStep(RunStepName.OCR, StepStatus.RUNNING))
