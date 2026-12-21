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

from translate_pdf_api.adapters.outbound.postgres.database import Database
from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.adapters.outbound.postgres.user_store import PostgresUserStore
from translate_pdf_api.application.ports import (
    Claim,
    ExecutionStore,
    Recovered,
    RecoveryStore,
    RunLost,
)
from translate_pdf_api.domain.file import StorageQuota
from translate_pdf_api.domain.llm import LlmSettings, LlmStepSettings
from translate_pdf_api.domain.run import (
    EventDetails,
    RunError,
    RunEventType,
    RunOptions,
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

    def test_a_released_run_keeps_its_attempts(self) -> None:
        """Restarting the workers never makes a run fail."""
        self.store.release(self._claim())
        self.assertEqual(self._state(), ("queued", None, 0))

        claim = self._claim()
        self.runs.request_cancel(self.user_id, self.run_id)
        self.store.release(claim)

        self.assertEqual(self._state(), ("canceled", None, 1))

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


class ExecutionStorePortTest(ModelTestCase):
    """The adapter follows its ports."""

    def test_ports(self) -> None:
        """Both the worker's and the recovery's."""
        self.assert_implements(PostgresExecutionStore, ExecutionStore)
        self.assert_implements(PostgresExecutionStore, RecoveryStore)
