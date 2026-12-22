"""Tokens that a user's runs used."""

from uuid import UUID

from ..domain.token_usage import TokenUsage
from .ports import TokenUsageStore


class TokenUsageReport:
    """Add up what LLM providers reported for a user."""

    def __init__(self, store: TokenUsageStore) -> None:
        self._store = store

    def recent(self, user_id: UUID, days: int) -> list[TokenUsage]:
        """Return the totals of the last days, most tokens first.

        Days are those of UTC, and today is the last one.
        """
        return self._store.recent_usage(user_id, days)
