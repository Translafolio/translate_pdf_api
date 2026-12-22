"""Domain objects for tests."""

from datetime import UTC, datetime
from uuid import UUID, uuid7

from translate_pdf_api.domain.llm import (
    LlmCredential,
    LlmProvider,
    LlmSettings,
    LlmStepSettings,
)
from translate_pdf_api.domain.run import (
    EventDetails,
    Run,
    RunError,
    RunErrorCause,
    RunEvent,
    RunEventType,
    RunOptions,
    RunStatus,
    RunStep,
    RunStepName,
    step_progress,
)
from translate_pdf_api.domain.text_extraction import (
    TextExtraction,
    TextExtractionOptions,
)

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def llm_settings(credential_id: UUID | None = None) -> LlmSettings:
    """Settings that use one model for every step."""
    return LlmSettings(LlmStepSettings(credential_id or uuid7(), "model"))


def credential(
    *,
    provider: LlmProvider = LlmProvider.OPENAI,
    base_url: str | None = None,
    verify_tls: bool = True,
    last_four: str | None = "1234",
    name: str = "main",
) -> LlmCredential:
    """A stored credential."""
    return LlmCredential(
        uuid7(), name, provider, base_url, verify_tls, last_four, NOW, NOW
    )


def run(
    status: RunStatus = RunStatus.QUEUED,
    *,
    finished: bool = False,
    rendering: bool = False,
    error: RunError | None = None,
    error_cause: RunErrorCause | None = None,
) -> Run:
    """A run that has not reported any progress."""
    return Run(
        id=uuid7(),
        file_id=uuid7(),
        status=status,
        rendering=rendering,
        options=RunOptions("eng", "es-MX"),
        llm=llm_settings(),
        steps=step_progress(status, {}, None),
        cache_hit=None,
        error=error,
        error_cause=error_cause,
        created_at=NOW,
        started_at=None,
        finished_at=NOW if finished else None,
    )


def text_extraction(
    status: RunStatus = RunStatus.QUEUED,
    *,
    finished: bool = False,
    ocr_model: LlmStepSettings | None = None,
) -> TextExtraction:
    """A text extraction that has not reported any progress."""
    return TextExtraction(
        id=uuid7(),
        file_id=uuid7(),
        status=status,
        options=TextExtractionOptions("eng"),
        ocr_model=ocr_model,
        reading=RunStep(RunStepName.OCR),
        error=None,
        error_cause=None,
        created_at=NOW,
        started_at=None,
        finished_at=NOW if finished else None,
    )


def event(sequence: int, type_: RunEventType, run_id: UUID | None = None) -> RunEvent:
    """A saved event without details."""
    return RunEvent(run_id or uuid7(), sequence, EventDetails(type_), NOW)
