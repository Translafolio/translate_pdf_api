"""Routes for series and terms."""

from translate_pdf_api.domain.glossary import GlossaryTerm, TermKind

from .....support.api import AUTHORIZATION, ApiTestCase


class GlossaryRoutesTest(ApiTestCase):
    """Both need a token."""

    def test_save_series(self) -> None:
        """Titles are trimmed and passed on."""
        response = self.client.post(
            "/v1/series",
            json={"title": " Title ", "aliases": ["Other"]},
            headers=AUTHORIZATION,
        )

        self.assertEqual(response.status_code, 204)
        self.glossary.save_series.assert_called_once_with("Title", ["Other"])

    def test_save_term(self) -> None:
        """The term of the body."""
        body = {
            "series": "S",
            "source_language": "eng",
            "source_term": "term",
            "translations": {"es-MX": "palabra"},
        }

        response = self.client.post(
            "/v1/glossary-terms", json=body, headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 204)
        self.glossary.save_term.assert_called_once_with(
            GlossaryTerm("S", "eng", "term", TermKind.OTHER, {"es-MX": "palabra"})
        )

    def test_secured(self) -> None:
        """Without a token, nothing is saved."""
        for path in ("/v1/series", "/v1/glossary-terms"):
            with self.subTest(path=path):
                self.assert_problem(
                    self.client.post(path, json={}), 401, "unauthenticated"
                )
        self.glossary.save_series.assert_not_called()
