"""Token usage of runs as rows."""

from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from psycopg2.extensions import cursor as Cursor

from ....domain.llm import LlmProvider, LlmStep
from ....domain.token_usage import TokenCounts, TokenUsage

type UsageRow = tuple[str, str, str, int, int, int, int]


def add_token_usage(
    cursor: Cursor, user_id: UUID, run_id: UUID, usage: Sequence[TokenUsage]
) -> None:
    """Add to what a run used today. The caller holds the lock on the run's row."""
    for item in usage:
        cursor.execute(
            """
            INSERT INTO api.token_usage AS t (
                user_id, run_id, step, provider, model,
                prompt_tokens, completion_tokens, calls, unreported_calls
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (run_id, step, used_on) DO UPDATE SET
                prompt_tokens = t.prompt_tokens + EXCLUDED.prompt_tokens,
                completion_tokens = t.completion_tokens + EXCLUDED.completion_tokens,
                calls = t.calls + EXCLUDED.calls,
                unreported_calls = t.unreported_calls + EXCLUDED.unreported_calls
            """,
            (
                user_id,
                run_id,
                item.step.value,
                item.provider.value,
                item.model,
                item.counts.prompt_tokens,
                item.counts.completion_tokens,
                item.counts.calls,
                item.counts.unreported_calls,
            ),
        )


def load_run_usage(
    cursor: Cursor, user_id: UUID, run_ids: list[UUID]
) -> dict[UUID, tuple[TokenUsage, ...]]:
    """Return the totals of those of the runs that used tokens, by step in order."""
    cursor.execute(
        """
        SELECT run_id, step, provider, model, SUM(prompt_tokens)::bigint,
               SUM(completion_tokens)::bigint, SUM(calls), SUM(unreported_calls)
        FROM api.token_usage WHERE user_id = %s AND run_id = ANY(%s)
        GROUP BY run_id, step, provider, model ORDER BY step, provider, model
        """,
        (user_id, run_ids),
    )
    found: defaultdict[UUID, list[TokenUsage]] = defaultdict(list)
    for row in cursor.fetchall():
        found[row[0]].append(usage_from_row(row[1:]))
    return {run_id: tuple(usage) for run_id, usage in found.items()}


def usage_from_row(row: UsageRow) -> TokenUsage:
    """Build the usage from step, provider, model and the four counts."""
    return TokenUsage(
        LlmStep(row[0]), LlmProvider(row[1]), row[2], TokenCounts(*row[3:])
    )
