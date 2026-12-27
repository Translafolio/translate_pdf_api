"""Bodies about runs and their events."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import AfterValidator, Field, StrictBool, StrictInt

from .....domain.run import (
    DocumentType,
    OcrEngine,
    OcrQuality,
    ProviderReason,
    Run,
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
from .base import LanguageCode, Schema
from .llm import SettingsBody
from .token_usage import TokenUsageBody

_MAX_PAGES = 1500


def _reject_duplicates(pages: list[int]) -> list[int]:
    if len(set(pages)) != len(pages):
        raise ValueError("Each page may appear only once")
    return pages


type Pages = Annotated[
    list[Annotated[StrictInt, Field(ge=1, le=_MAX_PAGES)]],
    Field(
        min_length=1, max_length=_MAX_PAGES, json_schema_extra={"uniqueItems": True}
    ),
    AfterValidator(_reject_duplicates),
]


class RunOptionsBody(Schema):
    """What to do in a run."""

    source_language: LanguageCode
    target_language: LanguageCode
    document_type: DocumentType = DocumentType.MANGA
    ocr_engine: OcrEngine = OcrEngine.RAPIDOCR
    ocr_quality: OcrQuality = OcrQuality.MEDIUM
    pages: Pages | None = None
    no_cache: StrictBool = False
    llm: SettingsBody | None = None

    def to_domain(self) -> RunOptions:
        """Build the options, without the models."""
        return RunOptions(
            source_language=self.source_language,
            target_language=self.target_language,
            document_type=self.document_type,
            ocr_engine=self.ocr_engine,
            ocr_quality=self.ocr_quality,
            pages=None if self.pages is None else tuple(sorted(self.pages)),
            no_cache=self.no_cache,
        )

    @classmethod
    def from_domain(cls, run: Run) -> Self:
        """Describe the options of a run, with the models it uses."""
        options = run.options
        return cls(
            source_language=options.source_language,
            target_language=options.target_language,
            document_type=options.document_type,
            ocr_engine=options.ocr_engine,
            ocr_quality=options.ocr_quality,
            pages=None if options.pages is None else list(options.pages),
            no_cache=options.no_cache,
            llm=SettingsBody.from_domain(run.llm),
        )


class RunStepBody(Schema):
    """Progress of one step."""

    name: RunStepName
    status: StepStatus
    completed_pages: int
    cached_pages: int
    total_pages: int | None

    @classmethod
    def from_domain(cls, step: RunStep) -> Self:
        """Describe a step."""
        return cls(
            name=step.name,
            status=step.status,
            completed_pages=step.completed_pages,
            cached_pages=step.cached_pages,
            total_pages=step.total_pages,
        )


class ProviderDiagnosticBody(Schema):
    """Bounded details of a failed model call."""

    kind: Annotated[str, Field(min_length=1, max_length=64)]
    code: Annotated[str, Field(min_length=1, max_length=64)] | None
    parameter: Annotated[str, Field(min_length=1, max_length=64)] | None
    status: Annotated[int, Field(ge=400, le=599)] | None
    reason: ProviderReason | None
    retry_after: Annotated[int, Field(ge=0, le=86400)] | None


class RunBody(Schema):
    """A run and its progress."""

    id: UUID
    file_id: UUID
    status: RunStatus
    rendering: bool
    options: RunOptionsBody
    steps: list[RunStepBody]
    token_usage: list[TokenUsageBody]
    cache_hit: bool | None
    error: RunError | None
    error_cause: RunErrorCause | None
    provider_diagnostic: ProviderDiagnosticBody | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_domain(cls, run: Run) -> Self:
        """Describe a run."""
        return cls(
            id=run.id,
            file_id=run.file_id,
            status=run.status,
            rendering=run.rendering,
            options=RunOptionsBody.from_domain(run),
            steps=[RunStepBody.from_domain(step) for step in run.steps],
            token_usage=[TokenUsageBody.from_domain(item) for item in run.token_usage],
            cache_hit=run.cache_hit,
            error=run.error,
            error_cause=run.error_cause,
            provider_diagnostic=(
                ProviderDiagnosticBody(**run.provider_diagnostic)
                if run.provider_diagnostic else None
            ),
            created_at=run.created_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )


class RunPageBody(Schema):
    """One page of runs."""

    items: list[RunBody]
    next_cursor: UUID | None


class RunEventBody(Schema):
    """Something that happened in a run."""

    sequence: int
    type: RunEventType
    step: RunStepName | None
    page: int | None
    completed_pages: int | None
    cached_pages: int | None
    total_pages: int | None
    error: RunError | None
    created_at: datetime

    @classmethod
    def from_domain(cls, event: RunEvent) -> Self:
        """Describe an event."""
        details = event.details
        return cls(
            sequence=event.sequence,
            type=details.type,
            step=details.step,
            page=details.page,
            completed_pages=details.completed_pages,
            cached_pages=details.cached_pages,
            total_pages=details.total_pages,
            error=details.error,
            created_at=event.created_at,
        )
