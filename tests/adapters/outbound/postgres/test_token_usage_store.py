"""Token usage of a user's last days."""

from uuid import UUID

from translate_pdf_api.adapters.outbound.postgres.execution_store import (
    PostgresExecutionStore,
)
from translate_pdf_api.adapters.outbound.postgres.token_usage_store import (
    PostgresTokenUsageStore,
)
from translate_pdf_api.application.ports import ExtractionClaim, TokenUsageStore
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.run import EventDetails, RunEventType, RunStepName
from translate_pdf_api.domain.token_usage import TokenCounts, TokenUsage

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase


class RecentUsageTest(DatabaseTestCase):
    """Two users with usage of their own."""

    def setUp(self) -> None:
        """Create both."""
        super().setUp()
        self.user_id = self.new_user().id
        self.other_id = self.new_user().id
        self.store = PostgresTokenUsageStore(self.database)

    def _add(
        self,
        user_id: UUID,
        tokens: int,
        *,
        days_ago: int = 0,
        step: str = "ocr",
        provider: str = "openai",
        model: str = "a",
    ) -> None:
        """Store one row, of a run that was deleted."""
        with self.admin() as cursor:
            cursor.execute(
                """
                INSERT INTO api.token_usage (
                    user_id, step, provider, model, used_on,
                    prompt_tokens, completion_tokens, calls, unreported_calls
                ) VALUES (
                    %s, %s, %s, %s,
                    (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - %s, %s, 1, 2, 1
                )
                """,
                (user_id, step, provider, model, days_ago, tokens),
            )

    def test_days(self) -> None:
        """Today is the last of them."""
        for days_ago, tokens in ((0, 1), (1, 10), (29, 1000), (30, 1000)):
            self._add(self.user_id, tokens, days_ago=days_ago)
        self._add(self.other_id, 7)

        for days, counts in (
            (1, TokenCounts(1, 1, 2, 1)),
            (2, TokenCounts(11, 2, 4, 2)),
            (29, TokenCounts(11, 2, 4, 2)),
            (30, TokenCounts(1011, 3, 6, 3)),
            (366, TokenCounts(2011, 4, 8, 4)),
        ):
            with self.subTest(days=days):
                self.assertEqual(
                    self.store.recent_usage(self.user_id, days),
                    [TokenUsage(LlmStep.OCR, LlmProvider.OPENAI, "a", counts)],
                )

    def test_groups(self) -> None:
        """By step, provider and model, most tokens first."""
        self._add(self.user_id, 5)
        self._add(self.user_id, 6, days_ago=3)
        self._add(self.user_id, 20, step="translation")
        self._add(self.user_id, 30, provider="groq")
        self._add(self.user_id, 8, model="b")
        self._add(self.user_id, 8, step="layout", model="b")

        found = self.store.recent_usage(self.user_id, 30)

        self.assertEqual(
            [
                (item.step.value, item.provider.value, item.model, item.counts)
                for item in found
            ],
            [
                ("ocr", "groq", "a", TokenCounts(30, 1, 2, 1)),
                ("translation", "openai", "a", TokenCounts(20, 1, 2, 1)),
                ("ocr", "openai", "a", TokenCounts(11, 2, 4, 2)),
                ("ocr", "openai", "b", TokenCounts(8, 1, 2, 1)),
                ("layout", "openai", "b", TokenCounts(8, 1, 2, 1)),
            ],
        )

    def test_text_extraction(self) -> None:
        """What its worker reported counts like that of a translation."""
        file = self.new_file(self.user_id)
        extraction = self.new_extraction(self.user_id, file.id)
        executions = PostgresExecutionStore(self.database)
        claim = executions.claim(extraction.id)
        if not isinstance(claim, ExtractionClaim):
            self.fail("Not queued")
        event = EventDetails(RunEventType.PAGE_COMPLETED, RunStepName.OCR, 1, 1, 0, 2)
        usage = TokenUsage(
            LlmStep.OCR, LlmProvider.OPENAI, "eyes", TokenCounts(10, 5, 1, 0)
        )

        for _ in range(2):
            executions.add_event(claim, event, (usage,))

        self.assertEqual(
            self.store.recent_usage(self.user_id, 1),
            [
                TokenUsage(
                    LlmStep.OCR, LlmProvider.OPENAI, "eyes", TokenCounts(20, 10, 2, 0)
                )
            ],
        )

    def test_nothing_used(self) -> None:
        """An empty list, also when others used something."""
        self._add(self.other_id, 1)

        self.assertEqual(self.store.recent_usage(self.user_id, 366), [])


class PortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same names and parameters."""
        self.assert_implements(PostgresTokenUsageStore, TokenUsageStore)
