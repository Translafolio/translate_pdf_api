"""Runs, as the user who starts them sees them."""

from pathlib import PurePath
from uuid import UUID

from ..domain.errors import ApplicationError, FieldError, ProblemCode
from ..domain.file import Download
from ..domain.llm import LlmSettings
from ..domain.run import MAX_ACTIVE_RUNS, Run, RunEvent, RunOptions
from .glossary import Glossary
from .llm import LlmConfiguration
from .ports import FileStore, Messenger, ResultStore, RunStore


class Runs:
    """Start, follow and cancel runs, and fetch their results."""

    def __init__(
        self,
        store: RunStore,
        files: FileStore,
        results: ResultStore,
        llm: LlmConfiguration,
        glossary: Glossary,
        messenger: Messenger,
    ) -> None:
        self._store = store
        self._files = files
        self._results = results
        self._llm = llm
        self._glossary = glossary
        self._messenger = messenger

    def start(
        self,
        user_id: UUID,
        file_id: UUID,
        options: RunOptions,
        llm: LlmSettings | None,
    ) -> tuple[Run, bool]:
        """Return a queued run, or the unfinished one that does the same, and if it is new."""
        file = self._files.get_file(user_id, file_id)
        self._glossary.check_language("source_language", options.source_language)
        self._glossary.check_language("target_language", options.target_language)
        if options.pages is not None and max(options.pages) > file.page_count:
            raise ApplicationError(
                ProblemCode.PAGE_OUT_OF_RANGE,
                "The PDF does not have all of these pages",
                errors=(FieldError("pages", f"The PDF has {file.page_count} pages"),),
            )
        settings = self._llm.settings_for_run(user_id, llm)
        run, is_new = self._store.create_run(
            user_id, file_id, options, settings, MAX_ACTIVE_RUNS
        )
        if is_new:
            self._messenger.events_saved()
        return run, is_new

    def list_runs(
        self, user_id: UUID, file_id: UUID | None, limit: int, before: UUID | None
    ) -> list[Run]:
        """Return the user's runs, newest first."""
        return self._store.list_runs(user_id, file_id, limit, before)

    def latest_runs(self, user_id: UUID, file_ids: list[UUID]) -> dict[UUID, Run]:
        """Return the newest run of each of these files that has one, by file."""
        if not file_ids:
            return {}
        return self._store.latest_runs(user_id, file_ids)

    def translated_pages(self, user_id: UUID, file_ids: list[UUID]) -> dict[UUID, int]:
        """Count the translated pages of each of these files that has some, by file."""
        if not file_ids:
            return {}
        return self._store.translated_pages(user_id, file_ids)

    def get(self, user_id: UUID, run_id: UUID) -> Run:
        """Return one of the user's runs."""
        return self._store.get_run(user_id, run_id)

    def events(
        self, user_id: UUID, run_id: UUID, after: int, limit: int
    ) -> list[RunEvent]:
        """Return the events that follow a sequence number."""
        return self._store.list_events(user_id, run_id, after, limit)

    def cancel(self, user_id: UUID, run_id: UUID) -> Run:
        """Cancel a run, at once when it is still queued."""
        run = self._store.request_cancel(user_id, run_id)
        if run.finished_at is None:
            self._messenger.cancel_requested(run_id)
        else:
            self._messenger.events_saved()
        return run

    def result(self, user_id: UUID, run_id: UUID) -> Download:
        """Return the translated PDF of a completed run, with its edits once rendered."""
        result = self._store.get_result(user_id, run_id)
        content = result.edited
        if content is None and result.cache_key is not None:
            content = self._results.load_pdf(result.cache_key)
        if content is None:
            raise ApplicationError(
                ProblemCode.RESULT_UNAVAILABLE,
                "The translated PDF is gone; run the file again",
            )
        stem = PurePath(result.file_name).stem
        return Download(f"{stem}.{result.target_language}.pdf", content)
