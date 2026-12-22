"""Text extractions, their events and texts, as their owner sees them."""

from collections.abc import Callable
from uuid import uuid7

from psycopg2.sql import SQL, Identifier

from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.extraction_store import (
    PostgresTextExtractionStore,
)
from translate_pdf_api.application.ports import (
    EventSource,
    ExtractionClaim,
    TextExtractionStore,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import StorageQuota
from translate_pdf_api.domain.llm import LlmStepSettings
from translate_pdf_api.domain.run import (
    EventDetails,
    OcrEngine,
    RunError,
    RunErrorCause,
    RunEventType,
    RunStatus,
    RunStep,
    RunStepName,
    StepStatus,
)
from translate_pdf_api.domain.text_extraction import (
    ExtractedPage,
    TextExtraction,
    TextExtractionOptions,
)

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase

_OPTIONS = TextExtractionOptions("eng")
_LLM_OPTIONS = TextExtractionOptions("eng", ocr_engine=OcrEngine.LLM_OCR)
_QUOTA = StorageQuota(1024)


class ExtractionStoreTestCase(DatabaseTestCase):
    """A user with a file."""

    def setUp(self) -> None:
        """Create the stores."""
        super().setUp()
        self.user_id = self.new_user().id
        self.file_id = self.new_file(self.user_id).id
        self.store = PostgresTextExtractionStore(self.database)
        self.executions = PostgresExecutionStore(self.database)

    def create(
        self,
        options: TextExtractionOptions = _OPTIONS,
        model: LlmStepSettings | None = None,
        max_active: int = 3,
        quota: StorageQuota = _QUOTA,
    ) -> tuple[TextExtraction, bool]:
        """Queue an extraction of the file."""
        return self.store.create_extraction(
            self.user_id, self.file_id, options, model, max_active, quota
        )

    def claim(self, extraction: TextExtraction) -> ExtractionClaim:
        """Start an extraction."""
        claim = self.executions.claim(extraction.id)
        if not isinstance(claim, ExtractionClaim):
            self.fail("Not queued")
        return claim

    def assert_refused[**P](
        self,
        code: ProblemCode,
        call: Callable[P, object],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> None:
        """Check that a call raises with a code."""
        with self.assertRaises(ApplicationError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)


class CreateExtractionTest(ExtractionStoreTestCase):
    """Queuing."""

    def test_new(self) -> None:
        """Queued, with its first event and no model."""
        extraction, is_new = self.create()

        self.assertTrue(is_new)
        self.assertEqual(
            (extraction.file_id, extraction.status, extraction.options),
            (self.file_id, RunStatus.QUEUED, _OPTIONS),
        )
        self.assertEqual(extraction.reading, RunStep(RunStepName.OCR))
        self.assertEqual(
            (extraction.ocr_model, extraction.error, extraction.finished_at),
            (None, None, None),
        )
        self.assertEqual(
            self.value("SELECT kind::text || llm_settings::text FROM api.runs"),
            "text_extraction{}",
        )
        events = self.store.list_events(self.user_id, extraction.id, 0, 10)
        self.assertEqual(
            [(event.sequence, event.details.type) for event in events],
            [(1, RunEventType.RUN_QUEUED)],
        )

    def test_same_again(self) -> None:
        """Only with the same options and model, and not without the cache."""
        model = LlmStepSettings(uuid7(), "a")
        first, _ = self.create(_LLM_OPTIONS, model, 9)

        self.assertEqual(self.create(_LLM_OPTIONS, model, 9), (first, False))
        for options, other in (
            (_LLM_OPTIONS, LlmStepSettings(model.credential_id, "b")),
            (TextExtractionOptions("jpn"), None),
            (TextExtractionOptions("eng", no_cache=True), None),
            (TextExtractionOptions("eng", no_cache=True), None),
        ):
            with self.subTest(options=options):
                self.assertTrue(self.create(options, other, 9)[1])

    def test_canceled_one_is_not_reused(self) -> None:
        """One that is stopping does not count."""
        extraction, _ = self.create()
        self.claim(extraction)
        self.store.request_cancel(self.user_id, extraction.id)

        self.assertTrue(self.create()[1])

    def test_too_many(self) -> None:
        """Unfinished translations count as well."""
        self.new_run(self.user_id, b"%PDF-other")

        self.assert_refused(
            ProblemCode.TOO_MANY_ACTIVE_RUNS, self.create, _OPTIONS, None, 1
        )
        self.assertTrue(self.create(max_active=2)[1])

    def test_file_of_someone_else(self) -> None:
        """Not found."""
        self.assert_refused(
            ProblemCode.NOT_FOUND,
            self.store.create_extraction,
            self.new_user().id,
            self.file_id,
            _OPTIONS,
            None,
            3,
            _QUOTA,
        )

    def test_full_storage(self) -> None:
        """The text read before counts, and an unfinished extraction is still found."""
        self.completed_extraction(self.user_id, self.file_id)
        used = len(b"%PDF-content") + len("one") + len("two")

        self.assert_refused(
            ProblemCode.STORAGE_FULL, self.create, quota=StorageQuota(used)
        )
        extraction, is_new = self.create(quota=StorageQuota(used + 1))
        self.assertTrue(is_new)
        self.assertEqual(self.create(quota=StorageQuota(used)), (extraction, False))

    def test_deleting_one_frees_its_text(self) -> None:
        """The file does not have to go."""
        extraction = self.completed_extraction(self.user_id, self.file_id)
        full = StorageQuota(len(b"%PDF-content") + 1)
        self.assert_refused(ProblemCode.STORAGE_FULL, self.create, quota=full)

        self.store.delete_extraction(self.user_id, extraction.id)

        self.assertTrue(self.create(quota=full)[1])


class ReadExtractionTest(ExtractionStoreTestCase):
    """Extractions, their progress and their texts."""

    def test_list(self) -> None:
        """Newest first, by file and cursor, without translations."""
        first, _ = self.create()
        second, _ = self.create(TextExtractionOptions("jpn"))
        self.new_run(self.user_id)
        other_file = self.new_file(self.user_id, b"%PDF-other")
        other = self.new_extraction(self.user_id, other_file.id)

        self.assertEqual(
            self.store.list_extractions(self.user_id, None, 10, None),
            [other, second, first],
        )
        self.assertEqual(
            self.store.list_extractions(self.user_id, self.file_id, 1, None), [second]
        )
        self.assertEqual(
            self.store.list_extractions(self.user_id, None, 10, second.id), [first]
        )
        self.assertEqual(
            self.store.list_extractions(self.new_user().id, None, 10, None), []
        )

    def test_not_found(self) -> None:
        """Translations, others' extractions and unknown IDs look the same."""
        extraction, _ = self.create()
        translation = self.new_run(self.user_id)
        for user_id, extraction_id in (
            (self.user_id, translation.id),
            (self.new_user().id, extraction.id),
            (self.user_id, uuid7()),
        ):
            with self.subTest(user_id=user_id, extraction_id=extraction_id):
                for call in (
                    self.store.get_extraction,
                    self.store.request_cancel,
                    self.store.delete_extraction,
                    self.store.has_finished,
                ):
                    self.assert_refused(
                        ProblemCode.NOT_FOUND, call, user_id, extraction_id
                    )
                for read in (self.store.list_events, self.store.list_pages):
                    self.assert_refused(
                        ProblemCode.NOT_FOUND, read, user_id, extraction_id, 0, 10
                    )

        self.assertEqual(self.count("runs"), 2)

    def test_progress_and_failure(self) -> None:
        """The counts of the last event, the model and the error."""
        model = LlmStepSettings(uuid7(), "gpt", 100, 10)
        extraction, _ = self.create(_LLM_OPTIONS, model)
        claim = self.claim(extraction)
        self.executions.add_event(
            claim,
            EventDetails(RunEventType.PAGE_COMPLETED, RunStepName.OCR, 1, 1, 1, 2),
        )

        running = self.store.get_extraction(self.user_id, extraction.id)
        self.assertEqual(
            running.reading, RunStep(RunStepName.OCR, StepStatus.RUNNING, 1, 1, 2)
        )
        self.assertEqual((running.ocr_model, running.options), (model, _LLM_OPTIONS))
        self.assertIsNotNone(running.started_at)
        self.assertFalse(self.store.has_finished(self.user_id, extraction.id))

        self.executions.fail(claim, RunError.OCR_FAILED, RunErrorCause.RATE_LIMITED)

        failed = self.store.get_extraction(self.user_id, extraction.id)
        self.assertEqual(
            (failed.status, failed.error, failed.error_cause),
            (RunStatus.FAILED, RunError.OCR_FAILED, RunErrorCause.RATE_LIMITED),
        )
        self.assertIsNotNone(failed.finished_at)
        self.assertTrue(self.store.has_finished(self.user_id, extraction.id))

    def test_cancel(self) -> None:
        """At once while queued, on request while running, and never afterwards."""
        queued, _ = self.create()
        canceled = self.store.request_cancel(self.user_id, queued.id)
        self.assertEqual(canceled.status, RunStatus.CANCELED)
        self.assert_refused(
            ProblemCode.RUN_FINISHED, self.store.request_cancel, self.user_id, queued.id
        )

        running, _ = self.create()
        claim = self.claim(running)
        asked = self.store.request_cancel(self.user_id, running.id)

        self.assertEqual(asked.status, RunStatus.RUNNING)
        self.assertTrue(self.executions.heartbeat(claim))

    def test_pages(self) -> None:
        """In order after a page number, and only once completed."""
        waiting, _ = self.create(TextExtractionOptions("jpn"))
        self.assert_refused(
            ProblemCode.RESULT_NOT_READY,
            self.store.list_pages,
            self.user_id,
            waiting.id,
            0,
            10,
        )
        extraction = self.completed_extraction(self.user_id, self.file_id)

        one, two = ExtractedPage(1, "one"), ExtractedPage(2, "two")
        for after, limit, expected in (
            (0, 10, [one, two]),
            (0, 1, [one]),
            (1, 10, [two]),
            (2, 10, []),
        ):
            with self.subTest(after=after, limit=limit):
                self.assertEqual(
                    self.store.list_pages(self.user_id, extraction.id, after, limit),
                    expected,
                )


class DeleteExtractionTest(ExtractionStoreTestCase):
    """What goes with an extraction, and what stays."""

    def test_finished(self) -> None:
        """Its text and events go. The file, others and the usage stay."""
        extraction = self.completed_extraction(self.user_id, self.file_id)
        other = self.completed_extraction(self.user_id, self.file_id)
        with self.admin() as cursor:
            cursor.execute(
                """
                INSERT INTO api.token_usage (
                    user_id, run_id, step, provider, model, prompt_tokens,
                    completion_tokens, calls, unreported_calls
                ) VALUES (%s, %s, 'ocr', 'openai', 'model', 5, 4, 1, 0)
                """,
                (self.user_id, extraction.id),
            )

        self.store.delete_extraction(self.user_id, extraction.id)

        self.assertEqual(
            self.store.list_extractions(self.user_id, self.file_id, 10, None), [other]
        )
        for table in ("run_events", "extracted_pages"):
            with self.subTest(table=table), self.admin() as cursor:
                query = SQL("SELECT DISTINCT run_id FROM api.{}")
                cursor.execute(query.format(Identifier(table)))
                self.assertEqual(cursor.fetchall(), [(other.id,)])
        self.assertEqual(self.count("files"), 1)
        with self.admin() as cursor:
            cursor.execute("SELECT run_id, prompt_tokens FROM api.token_usage")
            self.assertEqual(cursor.fetchall(), [(None, 5)])
        self.assert_refused(
            ProblemCode.NOT_FOUND,
            self.store.delete_extraction,
            self.user_id,
            extraction.id,
        )

    def test_only_when_it_is_over(self) -> None:
        """A worker may still write to a queued or running one."""
        extraction, _ = self.create()
        self.assert_active(extraction)
        claim = self.claim(extraction)
        self.assert_active(extraction)
        self.store.request_cancel(self.user_id, extraction.id)
        self.assert_active(extraction)

        self.executions.cancel(claim)
        self.store.delete_extraction(self.user_id, extraction.id)

        self.assertEqual((self.count("runs"), self.count("run_events")), (0, 0))

    def assert_active(self, extraction: TextExtraction) -> None:
        """Check that it can't be deleted yet, and stays."""
        self.assert_refused(
            ProblemCode.RUN_ACTIVE,
            self.store.delete_extraction,
            self.user_id,
            extraction.id,
        )
        self.assertEqual(self.count("runs"), 1)


class ExtractionStorePortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(PostgresTextExtractionStore, TextExtractionStore)
        self.assert_implements(PostgresTextExtractionStore, EventSource)
