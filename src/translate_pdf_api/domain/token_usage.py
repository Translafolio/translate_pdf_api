"""Tokens that the models of a run used."""

from dataclasses import dataclass

from .llm import LlmProvider, LlmStep


@dataclass(frozen=True)
class TokenCounts:
    """What some calls of a model used, as far as the provider reported it."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    # Calls whose tokens the provider did not report, so the counts lack them.
    unreported_calls: int = 0

    def since(self, earlier: TokenCounts) -> TokenCounts:
        """Return what was added to an earlier count."""
        return TokenCounts(
            max(self.prompt_tokens - earlier.prompt_tokens, 0),
            max(self.completion_tokens - earlier.completion_tokens, 0),
            max(self.calls - earlier.calls, 0),
            max(self.unreported_calls - earlier.unreported_calls, 0),
        )


@dataclass(frozen=True)
class StepTokens:
    """What the model of one step used."""

    step: LlmStep
    counts: TokenCounts


@dataclass(frozen=True)
class TokenUsage:
    """What a step used, and the model as the user wrote it."""

    step: LlmStep
    provider: LlmProvider
    model: str
    counts: TokenCounts
