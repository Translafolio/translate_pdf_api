"""Token usage in PostgreSQL."""

from uuid import UUID

from ....domain.token_usage import TokenUsage
from .database import Database
from .token_usage_rows import usage_from_row


class PostgresTokenUsageStore:
    """Add up what each user's runs used, also those that were deleted."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def recent_usage(self, user_id: UUID, days: int) -> list[TokenUsage]:
        """Return the totals of the last days, today included, most tokens first."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT step, provider, model, SUM(prompt_tokens)::bigint,
                       SUM(completion_tokens)::bigint, SUM(calls), SUM(unreported_calls)
                FROM api.token_usage
                WHERE user_id = %s
                  AND used_on > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - %s
                GROUP BY step, provider, model
                ORDER BY SUM(prompt_tokens + completion_tokens) DESC,
                         step, provider, model
                """,
                (user_id, days),
            )
            return [usage_from_row(row) for row in cursor.fetchall()]
