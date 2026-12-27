"""Conversion between runs and their rows."""

from typing import TypedDict
from uuid import UUID

from psycopg2.extensions import cursor as Cursor
from psycopg2.extras import Json

from ....domain.llm import LlmSettings, LlmStepSettings
from ....domain.run import (
    DocumentType,
    EventDetails,
    OcrEngine,
    OcrQuality,
    ProviderDiagnostic,
    RunError,
    RunErrorCause,
    RunEventType,
    RunOptions,
    RunStatus,
    RunStepName,
)


class OptionsJson(TypedDict):
    """Run options as stored in api.runs.options."""

    source_language: str
    target_language: str
    document_type: str
    ocr_engine: str
    ocr_quality: str
    pages: list[int] | None
    no_cache: bool


class StepSettingsJson(TypedDict):
    """Settings of one step as stored in api.runs.llm_settings."""

    credential_id: str
    model: str
    context_window_tokens: int | None
    max_output_tokens: int | None


def options_to_json(options: RunOptions) -> OptionsJson:
    """Describe run options for storage."""
    return {
        "source_language": options.source_language,
        "target_language": options.target_language,
        "document_type": options.document_type.value,
        "ocr_engine": options.ocr_engine.value,
        "ocr_quality": options.ocr_quality.value,
        "pages": None if options.pages is None else list(options.pages),
        "no_cache": options.no_cache,
    }


def options_from_json(value: OptionsJson) -> RunOptions:
    """Rebuild stored run options."""
    pages = value["pages"]
    return RunOptions(
        source_language=value["source_language"],
        target_language=value["target_language"],
        document_type=DocumentType(value["document_type"]),
        ocr_engine=OcrEngine(value["ocr_engine"]),
        ocr_quality=OcrQuality(value["ocr_quality"]),
        pages=None if pages is None else tuple(pages),
        no_cache=value["no_cache"],
    )


def step_to_json(settings: LlmStepSettings) -> StepSettingsJson:
    """Describe the model of one step for storage, without any key."""
    return {
        "credential_id": str(settings.credential_id),
        "model": settings.model,
        "context_window_tokens": settings.context_window_tokens,
        "max_output_tokens": settings.max_output_tokens,
    }


def step_from_json(value: StepSettingsJson) -> LlmStepSettings:
    """Rebuild the stored model of one step."""
    return LlmStepSettings(
        UUID(value["credential_id"]),
        value["model"],
        value["context_window_tokens"],
        value["max_output_tokens"],
    )


def llm_to_json(settings: LlmSettings) -> dict[str, StepSettingsJson]:
    """Describe model settings for storage, without any key."""
    steps = {"default": settings.default} | {
        step.value: value for step, value in settings.overrides().items()
    }
    return {step: step_to_json(value) for step, value in steps.items()}


def llm_from_json(value: dict[str, StepSettingsJson]) -> LlmSettings:
    """Rebuild stored model settings."""
    return LlmSettings(
        **{step: step_from_json(settings) for step, settings in value.items()}
    )


def event_from_row(row: tuple[object, ...]) -> EventDetails:
    """Build an event from type, step, page, the three counts and the error."""
    type_, step, page, completed, cached, total, error = row
    return EventDetails(
        type=RunEventType(str(type_)),
        step=None if step is None else RunStepName(str(step)),
        page=_count(page),
        completed_pages=_count(completed),
        cached_pages=_count(cached),
        total_pages=_count(total),
        error=None if error is None else RunError(str(error)),
    )


def insert_event(cursor: Cursor, run_id: UUID, event: EventDetails) -> None:
    """Append an event. The caller holds the lock on the run's row."""
    cursor.execute(
        """
        INSERT INTO api.run_events (
            run_id, sequence, type, step, page, completed_pages, cached_pages,
            total_pages, error_code
        )
        SELECT %(run)s, COALESCE(MAX(sequence), 0) + 1, %(type)s, %(step)s, %(page)s,
               %(completed)s, %(cached)s, %(total)s, %(error)s
        FROM api.run_events WHERE run_id = %(run)s
        """,
        {
            "run": run_id,
            "type": event.type.value,
            "step": None if event.step is None else event.step.value,
            "page": event.page,
            "completed": event.completed_pages,
            "cached": event.cached_pages,
            "total": event.total_pages,
            "error": None if event.error is None else event.error.value,
        },
    )


def finish_run(
    cursor: Cursor,
    run_id: UUID,
    status: RunStatus,
    error: RunError | None = None,
    cause: RunErrorCause | None = None,
    diagnostic: ProviderDiagnostic | None = None,
) -> None:
    """End a run that failed or was canceled. The caller holds the lock on its row.

    The rendering of a completed run's pages ends otherwise: the run is completed
    again and keeps its result. A failure is told by a ``step_failed`` event.
    """
    cursor.execute("SELECT rendering FROM api.runs WHERE id = %s", (run_id,))
    row = cursor.fetchone()
    if row is not None and row[0]:
        end_rendering(cursor, run_id, error)
        return
    cursor.execute(
        """
        UPDATE api.runs
        SET status = %s, error_code = %s, error_cause = %s, provider_diagnostic = %s,
            finished_at = CURRENT_TIMESTAMP
        WHERE id = %s
        """,
        (
            status.value,
            None if error is None else error.value,
            None if cause is None else cause.value,
            None if diagnostic is None else Json(diagnostic),
            run_id,
        ),
    )
    type_ = (
        RunEventType.RUN_CANCELED
        if status is RunStatus.CANCELED
        else RunEventType.RUN_FAILED
    )
    insert_event(cursor, run_id, EventDetails(type_, error=error))


def end_rendering(cursor: Cursor, run_id: UUID, error: RunError | None = None) -> None:
    """Complete a run again after rendering its pages. The caller holds the lock."""
    if error is not None:
        cursor.execute(
            """
            SELECT type, step FROM api.run_events
            WHERE run_id = %s ORDER BY sequence DESC LIMIT 1
            """,
            (run_id,),
        )
        last = cursor.fetchone()
        # The SDK reports a failed step itself.
        if last is None or (last[0], last[1]) != ("step_failed", "rendering"):
            insert_event(
                cursor,
                run_id,
                EventDetails(
                    RunEventType.STEP_FAILED, step=RunStepName.RENDERING, error=error
                ),
            )
    cursor.execute(
        """
        UPDATE api.runs SET
            status = 'completed', finished_at = CURRENT_TIMESTAMP,
            rendering = FALSE, render_pages = NULL
        WHERE id = %s
        """,
        (run_id,),
    )
    insert_event(cursor, run_id, EventDetails(RunEventType.RUN_COMPLETED))


def _count(value: object) -> int | None:
    if value is None or isinstance(value, int):
        return value
    raise TypeError("A stored event holds an invalid number")
