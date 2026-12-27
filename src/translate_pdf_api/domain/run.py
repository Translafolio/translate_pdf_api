"""Runs, their progress and their events."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal, TypedDict
from uuid import UUID

from .llm import LlmSettings
from .token_usage import StepTokens, TokenUsage

MAX_ACTIVE_RUNS = 3
MAX_RUN_ATTEMPTS = 2
RUN_TIME_LIMIT = timedelta(hours=4)
# A worker shows this often that it is still working on its run.
HEARTBEAT_INTERVAL = timedelta(seconds=20)
# Without a sign of life for this long, the worker of a run is considered gone.
WORKER_LOST_AFTER = timedelta(minutes=2)
# A job that waits longer may have been lost, so it is sent again. A second copy of
# one that was not lost does no harm.
RESEND_JOB_AFTER = timedelta(minutes=10)
# Translated PDFs and what led to them are deleted after this long without use.
UNUSED_RESULT_LIFETIME = timedelta(days=90)


class DocumentType(StrEnum):
    """What a PDF holds, which decides how it is read and laid out."""

    MANGA = "manga"
    DOCUMENT = "document"


class OcrEngine(StrEnum):
    """How the text of a page is read."""

    RAPIDOCR = "rapidocr"
    LLM_OCR = "llm_ocr"
    PYMUPDF = "pymupdf"
    PYMUPDF4LLM = "pymupdf4llm"
    RAPIDTESS = "rapidtess"


class OcrQuality(StrEnum):
    """Resolution pages are read at."""

    LOW = "low"
    MEDIUM_LOW = "medium_low"
    MEDIUM = "medium"
    MEDIUM_HIGH = "medium_high"
    HIGH = "high"


@dataclass(frozen=True)
class RunOptions:
    """What to do in a run, apart from the models."""

    source_language: str
    target_language: str
    document_type: DocumentType = DocumentType.MANGA
    ocr_engine: OcrEngine = OcrEngine.RAPIDOCR
    ocr_quality: OcrQuality = OcrQuality.MEDIUM
    pages: tuple[int, ...] | None = None
    no_cache: bool = False


class RunKind(StrEnum):
    """What a run does. Each kind is shown to users as a resource of its own."""

    TRANSLATION = "translation"
    TEXT_EXTRACTION = "text_extraction"


class RunStatus(StrEnum):
    """State of a run."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"

    @property
    def is_final(self) -> bool:
        """Tell whether the run is over. Only rendering its pages again reopens it."""
        return self not in {RunStatus.QUEUED, RunStatus.RUNNING}


class RunStepName(StrEnum):
    """Processing steps, in order."""

    OCR = "ocr"
    TRANSLATION = "translation"
    RENDERING = "rendering"


class StepStatus(StrEnum):
    """State of a step."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


class RunError(StrEnum):
    """Why a run failed."""

    CREDENTIAL_UNAVAILABLE = "credential_unavailable"
    ENDPOINT_NOT_ALLOWED = "endpoint_not_allowed"
    OCR_ENGINE_UNAVAILABLE = "ocr_engine_unavailable"
    OCR_FAILED = "ocr_failed"
    TRANSLATION_FAILED = "translation_failed"
    RENDERING_FAILED = "rendering_failed"
    TIMED_OUT = "timed_out"
    WORKER_LOST = "worker_lost"
    INTERNAL_ERROR = "internal_error"


type ProviderReason = Literal[
    "billing_mode", "insufficient_credit", "image_unsupported", "invalid_image",
    "schema_unsupported", "invalid_key", "model_unavailable", "rate_limit",
    "context_limit", "payload_too_large", "access_denied", "invalid_response",
    "upstream_failure",
]


class ProviderDiagnostic(TypedDict):
    """Only classified metadata may leave the model process."""

    kind: str
    code: str | None
    parameter: str | None
    status: int | None
    reason: ProviderReason | None
    retry_after: int | None


class RunErrorCause(StrEnum):
    """What the model provider answered when it made a step fail."""

    PROVIDER_AUTH_FAILED = "provider_auth_failed"
    MODEL_NOT_FOUND = "model_not_found"
    RATE_LIMITED = "rate_limited"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    CONTEXT_TOO_LONG = "context_too_long"
    CONTENT_REFUSED = "content_refused"
    REQUEST_REJECTED = "request_rejected"
    PROVIDER_ERROR = "provider_error"


class RunEventType(StrEnum):
    """What happened in a run."""

    RUN_QUEUED = "run_queued"
    RUN_STARTED = "run_started"
    RUN_RETRIED = "run_retried"
    CACHE_HIT = "cache_hit"
    STEP_STARTED = "step_started"
    PAGE_COMPLETED = "page_completed"
    STEP_COMPLETED = "step_completed"
    STEP_FAILED = "step_failed"
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    RUN_CANCELED = "run_canceled"

    @property
    def ends_run(self) -> bool:
        """Tell whether no event can follow this one."""
        return self in {
            RunEventType.RUN_COMPLETED,
            RunEventType.RUN_FAILED,
            RunEventType.RUN_CANCELED,
        }


@dataclass(frozen=True)
class EventDetails:
    """An event before it is saved, when it has no sequence yet."""

    type: RunEventType
    step: RunStepName | None = None
    page: int | None = None
    completed_pages: int | None = None
    cached_pages: int | None = None
    total_pages: int | None = None
    error: RunError | None = None
    # What the models of the step used so far in this process. Saved as token usage of
    # the run, so a saved event has none.
    tokens_so_far: tuple[StepTokens, ...] = ()


@dataclass(frozen=True)
class RunEvent:
    """A saved event."""

    run_id: UUID
    sequence: int
    details: EventDetails
    created_at: datetime


@dataclass(frozen=True)
class RunStep:
    """Progress of one step."""

    name: RunStepName
    status: StepStatus = StepStatus.PENDING
    completed_pages: int = 0
    cached_pages: int = 0
    total_pages: int | None = None


@dataclass(frozen=True)
class Run:
    """A translation run and its progress."""

    id: UUID
    file_id: UUID
    status: RunStatus
    # Whether a queued or running status is that of rendering pages again.
    rendering: bool
    options: RunOptions
    llm: LlmSettings
    steps: tuple[RunStep, ...]
    cache_hit: bool | None
    error: RunError | None
    error_cause: RunErrorCause | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Of every attempt and rendering, by step.
    token_usage: tuple[TokenUsage, ...] = ()
    provider_diagnostic: ProviderDiagnostic | None = None


def step_progress(
    status: RunStatus,
    last_events: dict[RunStepName, EventDetails],
    cache_hit: EventDetails | None,
) -> tuple[RunStep, ...]:
    """Work out each step's state from the last event it reported.

    With a full cache hit no step runs, because the work of all three was done before.
    Only rendering the pages again reports a step after that, which then counts. Until
    it starts, being queued is the last event of that step.
    """
    return tuple(
        _step_from_cache_hit(name, cache_hit)
        if cache_hit is not None and name not in last_events
        else _step_from_event(name, status, last_events.get(name))
        for name in RunStepName
    )


def _step_from_cache_hit(name: RunStepName, cache_hit: EventDetails) -> RunStep:
    return RunStep(
        name,
        StepStatus.COMPLETED,
        cache_hit.completed_pages or 0,
        cache_hit.cached_pages or 0,
        cache_hit.total_pages,
    )


def _step_from_event(
    name: RunStepName, run_status: RunStatus, event: EventDetails | None
) -> RunStep:
    if event is None:
        return RunStep(name)
    if event.type is RunEventType.RUN_QUEUED:
        # A completed run that did not get to rendering its pages again.
        is_over = run_status is RunStatus.COMPLETED
        return RunStep(name, StepStatus.STOPPED if is_over else StepStatus.PENDING)
    if event.type is RunEventType.STEP_COMPLETED:
        status = StepStatus.COMPLETED
    elif event.type is RunEventType.STEP_FAILED:
        status = StepStatus.FAILED
    elif run_status is RunStatus.RUNNING:
        status = StepStatus.RUNNING
    else:
        status = StepStatus.STOPPED
    return RunStep(
        name,
        status,
        event.completed_pages or 0,
        event.cached_pages or 0,
        event.total_pages,
    )
