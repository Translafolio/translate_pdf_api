"""Routes that need no account."""

from translate_pdf_api.domain.glossary import Language

from .....support.api import ApiTestCase


class ServiceRoutesTest(ApiTestCase):
    """Languages and health."""

    def test_languages(self) -> None:
        """Code and name, without a token."""
        self.glossary.languages.return_value = [Language("eng", "English")]

        response = self.client.get("/v1/languages")

        self.assertEqual(response.json(), [{"code": "eng", "name": "English"}])

    def test_health(self) -> None:
        """Healthy with a database, unavailable without."""
        response = self.client.get("/v1/health")
        self.assertEqual(
            (response.status_code, response.json()), (200, {"status": "ok"})
        )

        self.is_healthy.return_value = False

        self.assert_problem(self.client.get("/v1/health"), 503, "unavailable")
