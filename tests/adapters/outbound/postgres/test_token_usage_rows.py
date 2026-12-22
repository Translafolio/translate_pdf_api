"""Token usage of runs, saved with their events."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import UUID

from psycopg2.errors import CheckViolation

from translate_pdf_api.adapters.outbound.postgres import run_store
from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.file_store import PostgresFileStore
from translate_pdf_api.adapters.outbound.postgres.run_store import PostgresRunStore
from translate_pdf_api.adapters.outbound.postgres.token_usage_rows import (
    load_run_usage,
)
from translate_pdf_api.application.ports import Claim, RunLost
from translate_pdf_api.domain.file import StorageQuota
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.run import (
    EventDetails,
    Run,
    RunError,
    RunEventType,
    RunStepName,
)
from translate_pdf_api.domain.token_usage import TokenCounts, TokenUsage

from ....support.database import DatabaseTestCase

_EVENT = EventDetails(RunEventType.STEP_COMPLETED, RunStepName.OCR)


def _usage(step: LlmStep, *counts: int) -> TokenUsage:
    return TokenUsage(step, LlmProvider.OPENAI, "model", TokenCounts(*counts))


class RunUsageTest(DatabaseTestCase):
    """A user with a running run."""

    def setUp(self) -> None:
        """Create the stores and start the run."""
        super().setUp()
        self.user_id = self.new_user().id
        self.runs = PostgresRunStore(self.database)
        self.executions = PostgresExecutionStore(self.database)
        self.run = self.new_run(self.user_id)
        self.claim = self._claim(self.run)

    def _claim(self, run: Run) -> Claim:
        claim = self.executions.claim(run.id)
        if claim is None:
            self.fail("Not queued")
        return claim

    def _found(self, run_id: UUID | None = None) -> tuple[TokenUsage, ...]:
        return self.runs.get_run(self.user_id, run_id or self.run.id).token_usage

    def _saved_steps(self) -> object:
        return self.value(
            "SELECT count(*) FROM api.run_events WHERE type = 'step_completed'"
        )

    def test_added_up_by_step(self) -> None:
        """One row for each step, in processing order."""
        self.assertEqual(self._found(), ())

        self.executions.add_event(
            self.claim,
            _EVENT,
            [_usage(LlmStep.FONT_SELECTION, 1, 1, 1, 0), _usage(LlmStep.OCR, 4, 3, 2, 1)],
        )
        self.executions.add_event(
            self.claim, _EVENT, [_usage(LlmStep.OCR, 40, 30, 20, 10)]
        )
        self.executions.add_event(self.claim, _EVENT)

        self.assertEqual(
            self._found(),
            (
                _usage(LlmStep.OCR, 44, 33, 22, 11),
                _usage(LlmStep.FONT_SELECTION, 1, 1, 1, 0),
            ),
        )
        self.assertEqual(self.count("token_usage"), 2)

    def test_more_than_one_day(self) -> None:
        """A row for each day, shown as one total."""
        usage = [_usage(LlmStep.OCR, 4, 3, 2, 1)]
        self.executions.add_event(self.claim, _EVENT, usage)
        with self.admin() as cursor:
            cursor.execute("UPDATE api.token_usage SET used_on = used_on - 1")
        self.executions.add_event(self.claim, _EVENT, usage)

        self.assertEqual(self.count("token_usage"), 2)
        self.assertEqual(self._found(), (_usage(LlmStep.OCR, 8, 6, 4, 2),))

    def test_beyond_32_bits(self) -> None:
        """Token counts can be that large."""
        self.executions.add_event(
            self.claim, _EVENT, [_usage(LlmStep.OCR, 2**40, 2**41, 1, 0)]
        )

        self.assertEqual(self._found(), (_usage(LlmStep.OCR, 2**40, 2**41, 1, 0),))

    def test_attempts_and_renderings(self) -> None:
        """All of them count, however they ended."""
        usage = [_usage(LlmStep.LAYOUT, 4, 3, 2, 1)]
        self.executions.add_event(self.claim, _EVENT, usage)
        self.executions.release(self.claim)
        claim = self._claim(self.run)
        self.executions.add_event(claim, _EVENT, usage)
        key = self.cache_pdf(b"%PDF-result")
        self.executions.complete(claim, key, None, cache_hit=False)
        self.runs.request_render(
            self.user_id, self.run.id, None, 3, StorageQuota(10_000)
        )
        claim = self._claim(self.run)
        self.executions.add_event(claim, _EVENT, usage)
        self.executions.fail(claim, RunError.RENDERING_FAILED)

        self.assertEqual(self._found(), (_usage(LlmStep.LAYOUT, 12, 9, 6, 3),))

    def test_saved_with_the_event_or_not_at_all(self) -> None:
        """One transaction, and only for the attempt that still has the run."""
        usage = [_usage(LlmStep.OCR, 1, 1, 1, 0)]
        with self.assertRaises(CheckViolation):
            self.executions.add_event(
                self.claim, _EVENT, [*usage, _usage(LlmStep.LAYOUT, 1, 1, 1, 2)]
            )
        self.assertEqual(self._saved_steps(), 0)
        with self.admin() as cursor:
            # As when another worker recovered the run.
            cursor.execute("UPDATE api.runs SET attempts = attempts + 1")
        with self.assertRaises(RunLost):
            self.executions.add_event(self.claim, _EVENT, usage)

        self.assertEqual(self.count("token_usage"), 0)
        self.assertEqual(self._saved_steps(), 0)

    def test_waits_for_the_account_first(self) -> None:
        """Requests lock the account and then the run, so the other way could block."""
        usage = [_usage(LlmStep.OCR, 1, 1, 1, 0)]
        with ThreadPoolExecutor(1) as threads:
            with self.admin() as cursor:
                cursor.execute(
                    "SELECT 1 FROM api.users WHERE id = %s FOR UPDATE", (self.user_id,)
                )
                saved = threads.submit(
                    self.executions.add_event, self.claim, _EVENT, usage
                )
                while not self.value(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
                    " AND datname = current_database()"
                ):
                    self.assertFalse(saved.done())
                cursor.execute(
                    "SELECT 1 FROM api.runs WHERE id = %s FOR UPDATE NOWAIT",
                    (self.run.id,),
                )
            self.assertFalse(saved.result(10))

        self.assertEqual(self._found(), tuple(usage))

    def test_lists(self) -> None:
        """Every run has its own, loaded at once, and only the user's."""
        other = self.new_run(self.user_id, b"%PDF-other")
        self.executions.add_event(
            self.claim, _EVENT, [_usage(LlmStep.OCR, 1, 1, 1, 0)]
        )
        self.executions.add_event(
            self._claim(other), _EVENT, [_usage(LlmStep.LAYOUT, 2, 2, 2, 0)]
        )

        with patch.object(run_store, "load_run_usage", wraps=load_run_usage) as load:
            found = self.runs.list_runs(self.user_id, None, 10, None)

        load.assert_called_once()
        self.assertEqual(
            [run.token_usage for run in found],
            [(_usage(LlmStep.LAYOUT, 2, 2, 2, 0),), (_usage(LlmStep.OCR, 1, 1, 1, 0),)],
        )
        stranger = self.new_user().id
        with self.database.transaction() as cursor:
            self.assertEqual(load_run_usage(cursor, stranger, [other.id]), {})

    def test_outlives_the_file(self) -> None:
        """But not the account."""
        self.executions.add_event(
            self.claim, _EVENT, [_usage(LlmStep.OCR, 1, 1, 1, 0)]
        )
        self.executions.cancel(self.claim)

        PostgresFileStore(self.database).delete_file(self.user_id, self.run.file_id)

        self.assertEqual(self.count("runs"), 0)
        self.assertEqual(
            self.value("SELECT count(*) FROM api.token_usage WHERE run_id IS NULL"), 1
        )
        with self.admin() as cursor:
            cursor.execute("DELETE FROM api.users")
        self.assertEqual(self.count("token_usage"), 0)
