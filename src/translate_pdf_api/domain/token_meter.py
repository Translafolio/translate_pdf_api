"""Counts each token of a process once."""

from .llm import LlmStep
from .run import EventDetails, RunStepName
from .token_usage import StepTokens, TokenCounts


class TokenMeter:
    """Turn the growing totals of one process's events into what each one adds.

    Every process counts from zero, so each attempt and each rendering of a run needs a
    meter of its own.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[RunStepName | None, LlmStep], TokenCounts] = {}

    def advance(self, event: EventDetails) -> tuple[StepTokens, ...]:
        """Return what was used since the previous event of the same step."""
        added: list[StepTokens] = []
        for total in event.tokens_so_far:
            key = (event.step, total.step)
            counts = total.counts.since(self._seen.get(key, TokenCounts()))
            self._seen[key] = total.counts
            if counts != TokenCounts():
                added.append(StepTokens(total.step, counts))
        return tuple(added)
