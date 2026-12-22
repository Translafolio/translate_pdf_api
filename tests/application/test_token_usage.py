"""Tokens that a user's runs used."""

import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.ports import TokenUsageStore
from translate_pdf_api.application.token_usage import TokenUsageReport


class TokenUsageReportTest(unittest.TestCase):
    """The totals of one user."""

    def test_recent(self) -> None:
        """The answer of the store."""
        store = Mock(spec=TokenUsageStore)
        user_id = uuid7()

        self.assertIs(
            TokenUsageReport(store).recent(user_id, 7), store.recent_usage.return_value
        )
        store.recent_usage.assert_called_once_with(user_id, 7)
