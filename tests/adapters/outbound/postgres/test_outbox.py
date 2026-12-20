"""Unsent events."""

from unittest.mock import patch

from translate_pdf_api.adapters.outbound.postgres import outbox
from translate_pdf_api.adapters.outbound.postgres.outbox import PostgresOutbox
from translate_pdf_api.application.ports import Outbox, UnsentEvent
from translate_pdf_api.domain.run import RunEventType

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase


class OutboxTest(DatabaseTestCase):
    """Two queued runs."""

    def setUp(self) -> None:
        """Queue them."""
        super().setUp()
        user = self.new_user()
        self.first = self.new_run(user.id, b"%PDF-1")
        self.second = self.new_run(user.id, b"%PDF-2")
        self.outbox = PostgresOutbox(self.database)

    def test_oldest_first_until_sent(self) -> None:
        """Sent events don't come again."""
        expected = [
            UnsentEvent(run.id, 1, RunEventType.RUN_QUEUED)
            for run in (self.first, self.second)
        ]
        self.assertEqual(self.outbox.pending(), expected)

        self.outbox.mark_published(expected[:1])

        self.assertEqual(self.outbox.pending(), expected[1:])
        self.outbox.mark_published(expected[1:])
        self.assertEqual(self.outbox.pending(), [])

    def test_in_batches(self) -> None:
        """Only the oldest ones at a time."""
        with patch.object(outbox, "_BATCH_SIZE", 1):
            self.assertEqual(
                [event.run_id for event in self.outbox.pending()], [self.first.id]
            )


class OutboxPortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(PostgresOutbox, Outbox)
