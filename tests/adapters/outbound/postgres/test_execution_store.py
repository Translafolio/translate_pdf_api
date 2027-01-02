"""Claims and recovery of runs, on a real database.

They need a database that may be changed, with every script of database/ applied:

    TEST_DB_PORT, TEST_DB_NAME, TEST_DB_USER, TEST_DB_PASSWORD

The tests are skipped without them.
"""

import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

from psycopg2.errors import UniqueViolation

from translate_pdf_api.adapters.outbound.postgres.database import Database
from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.extraction_store import (
    PostgresTextExtractionStore,
)
from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.adapters.outbound.postgres.user_store import PostgresUserStore
from translate_pdf_api.application.ports import (
    Claim,
    ExecutionStore,
    ExtractionClaim,
    Recovered,
    RecoveryStore,
    RenderJob,
    RunLost,
)
from translate_pdf_api.domain.file import StorageQuota
from translate_pdf_api.domain.llm import LlmSettings, LlmStepSettings
from translate_pdf_api.domain.run import (
    MAX_RUN_ATTEMPTS,
    EventDetails,
    OcrEngine,
    RunError,
    RunErrorCause,
    RunEventType,
    RunOptions,
    RunStepName,
    StepStatus,
)
from translate_pdf_api.domain.text_block import BlockEdit, BoundingBox
from translate_pdf_api.domain.text_extraction import (
    MAX_PAGE_TEXT_LENGTH,
    ExtractedPage,
    TextExtractionOptions,
)

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase

_LOST_AFTER = timedelta(minutes=2)
_RESEND_AFTER = timedelta(minutes=10)


@unittest.skipUnless("TEST_DB_PORT" in os.environ, "needs a test database")
class PostgresExecutionStoreTest(unittest.TestCase):
    """One new user, file and run for each test."""

    def setUp(self) -> None:
        """Queue a run."""
        self.database = Database(
            host="127.0.0.1",
            port=int(os.environ["TEST_DB_PORT"]),
            name=os.environ["TEST_DB_NAME"],
            user=os.environ["TEST_DB_USER"],
            password=os.environ["TEST_DB_PASSWORD"],
        )
        self.addCleanup(self.database.close)
        self.store = PostgresExecutionStore(self.database)
        self.runs = PostgresRunStore(self.database)
        name = f"test-{uuid4().hex[:12]}"
        users = PostgresUserStore(self.database, Mock())
        self.user_id = users.create_user(name, f"{name}@example.com", "unused").id
        with tempfile.NamedTemporaryFile() as content:
            content.write(b"%PDF-" + name.encode())
            content.flush()
            file, _ = PostgresFileStore(self.database).add_file(
                self.user_id,
                "a.pdf",
                Path(content.name),
                1,
                StorageQuota(1024),
            )
        run, _ = self.runs.create_run(
            self.user_id,
            file.id,
            RunOptions("eng", "es-MX"),
            LlmSettings(LlmStepSettings(uuid4(), "model")),
            3,
        )
        self.run_id: UUID = run.id

    def _claim(self) -> Claim:
        claim = self.store.claim(self.run_id)
        if claim is None:
            self.fail("The run was not queued")
        return claim

    def _lose_worker(self) -> None:
        with self.database.transaction() as cursor:
            cursor.execute(
                "UPDATE api.runs SET heartbeat_at = heartbeat_at - %s WHERE id = %s",
                (_LOST_AFTER * 2, self.run_id),
            )

    def _recover(self) -> None:
        self.store.recover(_LOST_AFTER, _RESEND_AFTER)

    def _state(self) -> tuple[str, str | None, int]:
        with self.database.transaction() as cursor:
            cursor.execute(
                "SELECT attempts FROM api.runs WHERE id = %s", (self.run_id,)
            )
            row = cursor.fetchone()
        run = self.runs.get_run(self.user_id, self.run_id)
        error = None if run.error is None else run.error.value
        return run.status.value, error, 0 if row is None else int(row[0])

    def _unsent_jobs(self) -> int:
        with self.database.transaction() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) FROM api.run_events
                WHERE run_id = %s AND type = 'run_queued' AND published_at IS NULL
                """,
                (self.run_id,),
            )
            row = cursor.fetchone()
        return 0 if row is None else int(row[0])

    def _publish(self, age: timedelta) -> None:
        with self.database.transaction() as cursor:
            cursor.execute(
                """
                UPDATE api.run_events SET published_at = CURRENT_TIMESTAMP - %s
                WHERE run_id = %s
                """,
                (age, self.run_id),
            )

    def test_a_run_is_claimed_once(self) -> None:
        """A second copy of the job does nothing."""
        self._claim()

        self.assertIsNone(self.store.claim(self.run_id))
        self.assertEqual(self._state(), ("running", None, 1))

    def test_a_live_run_is_left_alone(self) -> None:
        """A heartbeat keeps the run, however old its claim is."""
        claim = self._claim()
        self._lose_worker()

        self.assertFalse(self.store.heartbeat(claim))
        self._recover()

        self.assertEqual(self._state(), ("running", None, 1))

    def test_a_lost_run_is_tried_again_and_then_fails(self) -> None:
        """The last attempt ends with worker_lost, and old claims are void."""
        first = self._claim()
        self._publish(timedelta())
        self._lose_worker()
        self._recover()
        self.assertEqual(self._state(), ("queued", None, 1))
        self.assertEqual(self._unsent_jobs(), 1)

        self._claim()
        with self.assertRaises(RunLost):
            self.store.heartbeat(first)
        self._lose_worker()
        self._recover()

        self.assertEqual(self._state(), ("failed", "worker_lost", 2))

    def test_a_canceled_run_of_a_lost_worker_ends(self) -> None:
        """Nobody else would ever answer the cancellation."""
        claim = self._claim()
        self.runs.request_cancel(self.user_id, self.run_id)
        self.assertTrue(self.store.heartbeat(claim))
        self._lose_worker()

        self._recover()

        self.assertEqual(self._state(), ("canceled", None, 1))

    def test_a_released_run_loses_no_worker(self) -> None:
        """Restarting the workers never makes a run fail."""
        self.store.release(self._claim())
        self.assertEqual(self._state(), ("queued", None, 1))

        claim = self._claim()
        self.runs.request_cancel(self.user_id, self.run_id)
        self.store.release(claim)

        self.assertEqual(self._state(), ("canceled", None, 2))

    def test_only_an_old_job_is_sent_again(self) -> None:
        """A job that was just sent is probably still waiting."""
        self._publish(_RESEND_AFTER / 2)
        self._recover()
        self.assertEqual(self._unsent_jobs(), 0)

        self._publish(_RESEND_AFTER * 2)
        self._recover()

        self.assertEqual(self._unsent_jobs(), 1)


class PostgresExecutionWriteTest(DatabaseTestCase):
    """What the worker writes for its attempt."""

    def setUp(self) -> None:
        """Claim a run."""
        super().setUp()
        self.user_id = self.new_user().id
        self.run_id = self.new_run(self.user_id).id
        self.store = PostgresExecutionStore(self.database)
        claim = self.store.claim(self.run_id)
        if claim is None:
            self.fail("The run was not queued")
        self.claim = claim

    def _events(self) -> list[str]:
        runs = PostgresRunStore(self.database)
        events = runs.list_events(self.user_id, self.run_id, 0, 100)
        return [event.details.type.value for event in events]

    def test_claim_holds_everything_for_the_work(self) -> None:
        """User, file, options and models."""
        run = PostgresRunStore(self.database).get_run(self.user_id, self.run_id)

        self.assertEqual(
            self.claim,
            Claim(self.run_id, 1, self.user_id, run.file_id, run.options, run.llm),
        )
        self.assertIsNotNone(run.started_at)
        self.assertIsNone(self.store.claim(uuid4()))

    def test_add_event_and_complete(self) -> None:
        """A completed run has a result and no more writes."""
        self.assertFalse(
            self.store.add_event(self.claim, EventDetails(RunEventType.CACHE_HIT))
        )
        key = self.cache_pdf(b"%PDF-result")

        self.store.complete(self.claim, key, None, cache_hit=True)

        self.assertEqual(
            self._events(),
            ["run_queued", "run_started", "cache_hit", "run_completed"],
        )
        for write, values in (
            (self.store.add_event, (EventDetails(RunEventType.CACHE_HIT),)),
            (self.store.fail, (RunError.TIMED_OUT,)),
            (self.store.cancel, ()),
            (self.store.release, ()),
        ):
            with self.subTest(write=write.__name__), self.assertRaises(RunLost):
                write(self.claim, *values)

    def test_fail_and_cancel(self) -> None:
        """Both finish the run with their event."""
        self.store.fail(self.claim, RunError.OCR_FAILED)

        self.assertEqual(self._events()[-1], "run_failed")
        self.assertEqual(
            self.value("SELECT error_code FROM api.runs"), "ocr_failed"
        )

        other = self.new_run(self.user_id, b"%PDF-2")
        claim = self.store.claim(other.id)
        if claim is None:
            self.fail("The run was not queued")
        self.store.cancel(claim)
        self.assertEqual(
            self.value("SELECT status FROM api.runs WHERE id = %s", other.id),
            "canceled",
        )

    def test_cause_of_a_failure(self) -> None:
        """Saved and read back, with or without one."""
        runs = PostgresRunStore(self.database)
        for number, cause in enumerate((*RunErrorCause, None)):
            with self.subTest(cause=cause):
                run = self.new_run(self.user_id, b"%%PDF-cause-%d" % number)
                self.assertIsNone(run.error_cause)
                claim = self.store.claim(run.id)
                if claim is None:
                    self.fail("The run was not queued")

                diagnostic = (
                    {"kind": "APIError", "code": None, "parameter": None, "status": 402, "reason": "billing_mode", "retry_after": None}
                    if cause else None
                )
                self.store.fail(claim, RunError.TRANSLATION_FAILED, cause, diagnostic)

                failed = runs.get_run(self.user_id, run.id)
                self.assertEqual(failed.provider_diagnostic, diagnostic)
                self.assertEqual(
                    (failed.error, failed.error_cause),
                    (RunError.TRANSLATION_FAILED, cause),
                )

    def test_recovery_counts(self) -> None:
        """Lost runs and jobs that are sent again."""
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.runs SET heartbeat_at = heartbeat_at - %s",
                (_LOST_AFTER * 2,),
            )

        self.assertEqual(
            self.store.recover(_LOST_AFTER, _RESEND_AFTER), Recovered(1, 0)
        )
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.run_events SET published_at = CURRENT_TIMESTAMP - %s",
                (_RESEND_AFTER * 2,),
            )
        self.assertEqual(
            self.store.recover(_LOST_AFTER, _RESEND_AFTER), Recovered(0, 1)
        )


class PostgresRenderWriteTest(DatabaseTestCase):
    """What the worker writes while it renders a completed run's pages again."""

    def setUp(self) -> None:
        """Queue the rendering of page 2 of a completed run."""
        super().setUp()
        self.user_id = self.new_user().id
        run, self.key = self.completed_run(self.user_id)
        self.run_id = run.id
        self.runs = PostgresRunStore(self.database)
        self.runs.request_render(
            self.user_id, self.run_id, (2,), 3, StorageQuota(1024 * 1024)
        )
        self.store = PostgresExecutionStore(self.database)

    def _claim(self) -> Claim:
        claim = self.store.claim(self.run_id)
        if claim is None:
            self.fail("The rendering was not queued")
        return claim

    def _events(self) -> list[tuple[str, str | None]]:
        events = self.runs.list_events(self.user_id, self.run_id, 0, 100)
        return [
            (event.details.type.value, None if event.details.step is None else event.details.step.value)
            for event in events
        ]

    def _state(self) -> tuple[object, ...]:
        with self.admin() as cursor:
            cursor.execute(
                "SELECT status, rendering, render_pages, error_code,"
                " finished_at IS NOT NULL, result_cache_key FROM api.runs"
            )
            row = cursor.fetchone()
        if row is None:
            self.fail("The run is gone")
        return (*row[:5], bytes(row[5]))

    def _completed_again(self) -> tuple[object, ...]:
        return ("completed", False, None, None, True, self.key)

    def test_claim_holds_the_rendering(self) -> None:
        """The pages and the result, without starting the run over."""
        claim = self._claim()

        self.assertEqual(claim.render, RenderJob(self.key, (2,)))
        # Attempts go on after those of the run itself.
        self.assertEqual(claim.attempt, 2)
        self.assertNotIn(("run_started", None), self._events()[3:])
        self.assertEqual(self._events()[-1], ("run_queued", None))

    def test_claim_of_every_page(self) -> None:
        """No pages means all of them."""
        with self.admin() as cursor:
            cursor.execute("UPDATE api.runs SET render_pages = NULL")

        self.assertEqual(self._claim().render, RenderJob(self.key, None))

    def test_edits_and_previous_pdf(self) -> None:
        """The run's edits, and the PDF rendered with them before, if any."""
        block_id = uuid4()
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.run_edits ("
                "run_id, block_id, translated_text, added_page, x, y, width, height, "
                "text_opacity, font_size, show_original)"
                " VALUES (%s, %s, 'mine', 1, 0, 0, 100, 25, 0.3, 16.5, TRUE)",
                (self.run_id, block_id),
            )
        claim = self._claim()

        edits = {
            block_id: BlockEdit(
                "mine",
                BoundingBox(0, 0, 100, 25),
                text_opacity=0.3,
                added_page=1,
                font_size=16.5,
                show_original=True,
            )
        }
        self.assertEqual(self.store.load_render_input(claim), (edits, None))
        self.store.complete_render(claim, b"%PDF-first")
        self.runs.request_render(
            self.user_id, self.run_id, None, 3, StorageQuota(1024 * 1024)
        )
        claim = self._claim()
        self.assertEqual(
            self.store.load_render_input(claim), (edits, b"%PDF-first")
        )

    def test_complete(self) -> None:
        """The PDF is kept and the run is completed again."""
        claim = self._claim()
        self.store.add_event(
            claim, EventDetails(RunEventType.STEP_STARTED, RunStepName.RENDERING)
        )

        self.store.complete_render(claim, b"%PDF-edited")
        self.store.complete_render(self._again(), b"%PDF-newer")

        self.assertEqual(self._state(), self._completed_again())
        self.assertEqual(
            bytes(self.value("SELECT content FROM api.edited_results")), b"%PDF-newer"
        )
        self.assertEqual(self._events()[-1], ("run_completed", None))
        with self.assertRaises(RunLost):
            self.store.complete_render(claim, b"%PDF-late")

    def _again(self) -> Claim:
        self.runs.request_render(
            self.user_id, self.run_id, (1,), 3, StorageQuota(1024 * 1024)
        )
        return self._claim()

    def test_failure_keeps_the_result(self) -> None:
        """The rendering step fails once, and the run is completed again."""
        claim = self._claim()

        self.store.fail(
            claim, RunError.RENDERING_FAILED, RunErrorCause.PROVIDER_AUTH_FAILED
        )

        self.assertEqual(self._state(), self._completed_again())
        self.assertIsNone(self.runs.get_run(self.user_id, self.run_id).error_cause)
        self.assertEqual(
            self._events()[-2:],
            [("step_failed", "rendering"), ("run_completed", None)],
        )
        claim = self._again()
        self.store.add_event(
            claim,
            EventDetails(
                RunEventType.STEP_FAILED,
                RunStepName.RENDERING,
                error=RunError.RENDERING_FAILED,
            ),
        )
        self.store.fail(claim, RunError.RENDERING_FAILED)
        self.assertEqual(
            [event for event in self._events() if event[0] == "step_failed"],
            [("step_failed", "rendering")] * 2,
        )

    def test_cancel_keeps_the_result(self) -> None:
        """Canceling, also while released, completes the run again."""
        self.store.cancel(self._claim())

        self.assertEqual(self._state(), self._completed_again())
        self.assertEqual(self._events()[-1], ("run_completed", None))

        claim = self._again()
        self.runs.request_cancel(self.user_id, self.run_id)
        self.store.release(claim)
        self.assertEqual(self._state(), self._completed_again())

    def test_step_of_each_rendering(self) -> None:
        """What an earlier rendering reported no longer counts once queued again."""

        def step() -> StepStatus:
            return self.runs.get_run(self.user_id, self.run_id).steps[2].status

        claim = self._claim()
        self.assertEqual(step(), StepStatus.PENDING)
        self.store.add_event(
            claim, EventDetails(RunEventType.STEP_COMPLETED, RunStepName.RENDERING)
        )
        self.store.complete_render(claim, b"%PDF-first")
        self.assertEqual(step(), StepStatus.COMPLETED)

        claim = self._again()
        self.assertEqual(step(), StepStatus.PENDING)
        self.store.cancel(claim)
        self.assertEqual(step(), StepStatus.STOPPED)

    def test_lost_too_often(self) -> None:
        """The rendering fails, and the run keeps its result."""
        self._claim()
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.runs SET lost_workers = %s, heartbeat_at = heartbeat_at - %s",
                (MAX_RUN_ATTEMPTS - 1, _LOST_AFTER * 2),
            )

        self.assertEqual(self.store.recover(_LOST_AFTER, _RESEND_AFTER).runs, 1)
        self.assertEqual(self._state(), self._completed_again())
        self.assertEqual(
            self._events()[-2:],
            [("step_failed", "rendering"), ("run_completed", None)],
        )


class PostgresExtractionWriteTest(DatabaseTestCase):
    """What the worker writes for a text extraction."""

    def setUp(self) -> None:
        """Queue one with a model."""
        super().setUp()
        self.user_id = self.new_user().id
        self.file_id = self.new_file(self.user_id).id
        self.store = PostgresExecutionStore(self.database)
        self.extractions = PostgresTextExtractionStore(self.database)
        self.options = TextExtractionOptions("eng", ocr_engine=OcrEngine.LLM_OCR)
        self.model = LlmStepSettings(uuid4(), "model")
        extraction, _ = self.extractions.create_extraction(
            self.user_id, self.file_id, self.options, self.model, 3, StorageQuota(1024)
        )
        self.extraction_id = extraction.id

    def _claim(self) -> ExtractionClaim:
        claim = self.store.claim(self.extraction_id)
        if not isinstance(claim, ExtractionClaim):
            self.fail("The extraction was not queued")
        return claim

    def test_claim_says_which_kind_it_is(self) -> None:
        """With its own options and only the model that reads."""
        self.assertEqual(
            self._claim(),
            ExtractionClaim(
                self.extraction_id,
                1,
                self.user_id,
                self.file_id,
                self.options,
                self.model,
            ),
        )

    def test_complete(self) -> None:
        """The text is there together with the end, and no more writes."""
        claim = self._claim()
        sdk_run_id = self.sdk_run()

        self.store.complete_extraction(
            claim,
            [ExtractedPage(2, "a\0b\ud800c \U0001f600"), ExtractedPage(1, "")],
            sdk_run_id,
            cache_hit=True,
        )

        # PostgreSQL can't store NUL characters or lone surrogates.
        self.assertEqual(
            self.extractions.list_pages(self.user_id, self.extraction_id, 0, 10),
            [ExtractedPage(1, ""), ExtractedPage(2, "abc \U0001f600")],
        )
        with self.admin() as cursor:
            cursor.execute("SELECT status, cache_hit, sdk_run_id FROM api.runs")
            self.assertEqual(cursor.fetchone(), ("completed", True, sdk_run_id))
        events = self.extractions.list_events(self.user_id, self.extraction_id, 0, 9)
        self.assertEqual(
            [event.details.type.value for event in events],
            ["run_queued", "run_started", "run_completed"],
        )
        with self.assertRaises(RunLost):
            self.store.complete_extraction(claim, [], sdk_run_id, cache_hit=True)

    def test_long_text(self) -> None:
        """Only its start is kept, by characters and not by bytes."""
        for length in (MAX_PAGE_TEXT_LENGTH, MAX_PAGE_TEXT_LENGTH + 1):
            with self.subTest(length=length):
                extraction = self.new_extraction(self.user_id, self.file_id)
                claim = self.store.claim(extraction.id)
                if not isinstance(claim, ExtractionClaim):
                    self.fail("The extraction was not queued")

                self.store.complete_extraction(
                    claim,
                    [ExtractedPage(1, "é" * length)],
                    self.sdk_run(),
                    cache_hit=False,
                )

                self.assertEqual(
                    self.extractions.list_pages(self.user_id, extraction.id, 0, 1),
                    [ExtractedPage(1, "é" * MAX_PAGE_TEXT_LENGTH)],
                )

    def test_replaced_worker_writes_nothing(self) -> None:
        """Its text would mix with that of the new attempt."""
        old = self._claim()
        with self.admin() as cursor:
            cursor.execute("UPDATE api.runs SET attempts = 2")

        with self.assertRaises(RunLost):
            self.store.complete_extraction(
                old, [ExtractedPage(1, "old")], self.sdk_run(), cache_hit=False
            )

        self.assertEqual(self.count("extracted_pages"), 0)

    def test_all_or_nothing(self) -> None:
        """A page that can't be saved leaves the extraction running."""
        claim = self._claim()
        page = ExtractedPage(1, "twice")

        with self.assertRaises(UniqueViolation):
            self.store.complete_extraction(
                claim, [page, page], self.sdk_run(), cache_hit=False
            )

        self.assertEqual(self.count("extracted_pages"), 0)
        self.assertFalse(self.store.heartbeat(claim))

    def test_recovered_like_any_run(self) -> None:
        """A lost worker's extraction is tried again, and its job is sent again."""
        self._claim()
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.runs SET heartbeat_at = heartbeat_at - %s",
                (_LOST_AFTER * 2,),
            )

        self.assertEqual(
            self.store.recover(_LOST_AFTER, _RESEND_AFTER), Recovered(1, 0)
        )

        self.assertEqual(self._claim().attempt, 2)


class ExecutionStorePortTest(ModelTestCase):
    """The adapter follows its ports."""

    def test_ports(self) -> None:
        """Both the worker's and the recovery's."""
        self.assert_implements(PostgresExecutionStore, ExecutionStore)
        self.assert_implements(PostgresExecutionStore, RecoveryStore)
