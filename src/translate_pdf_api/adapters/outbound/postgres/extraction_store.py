"""Text extractions in PostgreSQL, for the users who own them."""

from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.file import StorageQuota
from ....domain.llm import LlmStepSettings
from ....domain.run import (
    RunError,
    RunErrorCause,
    RunEvent,
    RunKind,
    RunStatus,
    RunStepName,
    step_progress,
)
from ....domain.text_extraction import (
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)
from .database import Database
from .extraction_rows import (
    extraction_options_from_json,
    extraction_options_to_json,
    ocr_model_from_json,
    ocr_model_to_json,
)
from .run_queue import (
    cancel_run,
    delete_run,
    last_events,
    list_run_ids,
    queue_run,
    run_events,
    run_status,
)

_KIND = RunKind.TEXT_EXTRACTION


class PostgresTextExtractionStore:
    """Keep text extractions, which are runs that only read, and their texts."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def create_extraction(
        self,
        user_id: UUID,
        file_id: UUID,
        options: TextExtractionOptions,
        ocr_model: LlmStepSettings | None,
        max_active: int,
        quota: StorageQuota,
    ) -> tuple[TextExtraction, bool]:
        """Queue an extraction, unless an unfinished one already does the same."""
        with self._database.transaction() as cursor:
            extraction_id, is_new = queue_run(
                cursor,
                user_id,
                file_id,
                _KIND,
                extraction_options_to_json(options),
                ocr_model_to_json(ocr_model),
                max_active,
                quota,
            )
            return _get_extraction(cursor, user_id, extraction_id), is_new

    def get_extraction(self, user_id: UUID, extraction_id: UUID) -> TextExtraction:
        """Return one of the user's extractions."""
        with self._database.transaction() as cursor:
            return _get_extraction(cursor, user_id, extraction_id)

    def list_extractions(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[TextExtraction]:
        """Return the user's extractions, newest first."""
        with self._database.transaction() as cursor:
            found = list_run_ids(cursor, user_id, _KIND, file_id, limit, before)
            return _load_extractions(cursor, user_id, found)

    def request_cancel(self, user_id: UUID, extraction_id: UUID) -> TextExtraction:
        """Cancel a queued extraction, or ask for a running one to be stopped."""
        with self._database.transaction() as cursor:
            cancel_run(cursor, user_id, extraction_id, _KIND)
            return _get_extraction(cursor, user_id, extraction_id)

    def delete_extraction(self, user_id: UUID, extraction_id: UUID) -> None:
        """Delete a finished extraction and its text."""
        with self._database.transaction() as cursor:
            delete_run(cursor, user_id, extraction_id, _KIND)

    def has_finished(self, user_id: UUID, run_id: UUID) -> bool:
        """Tell whether an extraction is over."""
        with self._database.transaction() as cursor:
            return run_status(cursor, user_id, run_id, _KIND).is_final

    def list_events(
        self, user_id: UUID, run_id: UUID, after: int, limit: int
    ) -> list[RunEvent]:
        """Return the events that follow a sequence number."""
        with self._database.transaction() as cursor:
            return run_events(cursor, user_id, run_id, _KIND, after, limit)

    def list_pages(
        self, user_id: UUID, extraction_id: UUID, after: int, limit: int
    ) -> list[ExtractedPage]:
        """Return the pages that follow a page number, or raise before completion."""
        with self._database.transaction() as cursor:
            status = run_status(cursor, user_id, extraction_id, _KIND)
            if status is not RunStatus.COMPLETED:
                raise ApplicationError(
                    ProblemCode.RESULT_NOT_READY, "The extraction has not completed"
                )
            cursor.execute(
                """
                SELECT page, text FROM api.extracted_pages
                WHERE run_id = %s AND page > %s ORDER BY page LIMIT %s
                """,
                (extraction_id, after, limit),
            )
            return [ExtractedPage(*row) for row in cursor.fetchall()]


def _get_extraction(
    cursor: Cursor, user_id: UUID, extraction_id: UUID
) -> TextExtraction:
    found = _load_extractions(cursor, user_id, [extraction_id])
    if not found:
        raise not_found()
    return found[0]


def _load_extractions(
    cursor: Cursor, user_id: UUID, extraction_ids: list[UUID]
) -> list[TextExtraction]:
    """Load the user's extractions and their progress, newest first."""
    by_step, cache_hits = last_events(cursor, extraction_ids)
    cursor.execute(
        """
        SELECT r.id, r.file_id, r.status, r.options, r.llm_settings, r.error_code,
               r.error_cause, r.created_at, r.started_at, r.finished_at, r.provider_diagnostic
        FROM api.runs r JOIN api.files f ON f.id = r.file_id
        WHERE f.owner_id = %s AND r.id = ANY(%s) AND r.kind = %s ORDER BY r.id DESC
        """,
        (user_id, extraction_ids, _KIND.value),
    )
    found: list[TextExtraction] = []
    for row in cursor.fetchall():
        status = RunStatus(row[2])
        steps = step_progress(status, by_step[row[0]], cache_hits.get(row[0]))
        found.append(
            TextExtraction(
                id=row[0],
                file_id=row[1],
                status=status,
                options=extraction_options_from_json(row[3]),
                ocr_model=ocr_model_from_json(row[4]),
                reading=next(step for step in steps if step.name is RunStepName.OCR),
                error=None if row[5] is None else RunError(row[5]),
                error_cause=None if row[6] is None else RunErrorCause(row[6]),
                created_at=row[7],
                started_at=row[8],
                finished_at=row[9],
                provider_diagnostic=row[10],
            )
        )
    return found
