"""Routes for token usage."""

from translate_pdf_api.adapters.inbound.http.schemas.token_usage import TokenUsageBody
from translate_pdf_api.domain.llm import LlmProvider, LlmStep
from translate_pdf_api.domain.token_usage import TokenCounts, TokenUsage

from .....support.api import AUTHORIZATION, ApiTestCase

_PATH = "/v1/users/me/token-usage"


class TokenUsageRoutesTest(ApiTestCase):
    """The totals of the signed-in user."""

    def test_totals(self) -> None:
        """Of the days asked for, in the order of the use case."""
        usage = [
            TokenUsage(step, LlmProvider.OPENAI, "model", TokenCounts(4, 3, 2, 1))
            for step in (LlmStep.TRANSLATION, LlmStep.OCR)
        ]
        self.token_usage.recent.return_value = usage

        for query, days in (("", 30), ("?days=1", 1), ("?days=366", 366)):
            with self.subTest(query=query):
                response = self.client.get(_PATH + query, headers=AUTHORIZATION)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.json(),
                    [
                        TokenUsageBody.from_domain(item).model_dump(mode="json")
                        for item in usage
                    ],
                )
                self.token_usage.recent.assert_called_with(self.session.user_id, days)

    def test_refused(self) -> None:
        """Days outside the contract, and requests without a token."""
        for days in ("0", "367", "a", ""):
            with self.subTest(days=days):
                self.assert_problem(
                    self.client.get(f"{_PATH}?days={days}", headers=AUTHORIZATION),
                    422,
                    "invalid_request",
                )
        self.assert_problem(self.client.get(_PATH), 401, "unauthenticated")
        self.token_usage.recent.assert_not_called()
