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
from translate_pdf_api.application.ports import Claim, RunLost
from translate_pdf_api.domain.llm import LlmSettings, LlmStepSettings
from translate_pdf_api.domain.run import RunOptions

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
                self.user_id, "a.pdf", Path(content.name), 1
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
