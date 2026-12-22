"""Tokens that models used."""

from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.token_usage import StepTokens, TokenCounts, TokenUsage

from ..support.models import ModelTestCase


class TokenUsageTest(ModelTestCase):
    """Counts, and what they belong to."""

    def test_models(self) -> None:
        """Counting starts at zero."""
        names = ("prompt_tokens", "completion_tokens", "calls", "unreported_calls")
        self.assert_dataclass(
            TokenCounts, dict.fromkeys(names, int), dict.fromkeys(names, 0)
        )
        self.assert_dataclass(StepTokens, {"step": LlmStep, "counts": TokenCounts})
        self.assert_dataclass(
            TokenUsage,
            {
                "step": LlmStep,
                "provider": LlmProvider,
                "model": str,
                "counts": TokenCounts,
            },
        )

    def test_since(self) -> None:
        """What was added, which is never negative."""
        earlier = TokenCounts(1, 2, 3, 4)

        self.assertEqual(
            TokenCounts(11, 22, 33, 44).since(earlier), TokenCounts(10, 20, 30, 40)
        )
        self.assertEqual(TokenCounts().since(earlier), TokenCounts())
