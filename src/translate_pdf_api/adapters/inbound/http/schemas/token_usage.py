"""Bodies about token usage."""

from typing import Self

from .....domain.llm import LlmProvider, LlmStep
from .....domain.token_usage import TokenUsage
from .base import Schema


class TokenUsageBody(Schema):
    """What a model used in one step."""

    step: LlmStep
    provider: LlmProvider
    model: str
    prompt_tokens: int
    completion_tokens: int
    calls: int
    unreported_calls: int

    @classmethod
    def from_domain(cls, usage: TokenUsage) -> Self:
        """Describe the usage."""
        return cls(
            step=usage.step,
            provider=usage.provider,
            model=usage.model,
            prompt_tokens=usage.counts.prompt_tokens,
            completion_tokens=usage.counts.completion_tokens,
            calls=usage.counts.calls,
            unreported_calls=usage.counts.unreported_calls,
        )
