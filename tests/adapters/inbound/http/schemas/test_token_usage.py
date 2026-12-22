"""Bodies about token usage."""

from translate_pdf_api.adapters.inbound.http.schemas.token_usage import TokenUsageBody
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.token_usage import TokenCounts, TokenUsage

from .....support.schemas import SchemaTestCase


class TokenUsageBodyTest(SchemaTestCase):
    """What a model used in one step."""

    def test_from_domain(self) -> None:
        """Every count, next to the step and model."""
        usage = TokenUsage(
            LlmStep.LAYOUT, LlmProvider.GROQ, "model", TokenCounts(4, 3, 2, 1)
        )

        body = TokenUsageBody.from_domain(usage).model_dump(mode="json")

        self.assertEqual(
            body,
            {
                "step": "layout",
                "provider": "groq",
                "model": "model",
                "prompt_tokens": 4,
                "completion_tokens": 3,
                "calls": 2,
                "unreported_calls": 1,
            },
        )
        self.assert_fields(TokenUsageBody, list(body), {})
