"""Routes for series and terms."""

from translate_pdf_api.domain.glossary import (
    GlossaryTerm,
    SavedSeries,
    SavedTerm,
    TermKind,
)

from .....support.api import AUTHORIZATION, ApiTestCase


class GlossaryRoutesTest(ApiTestCase):
    """All need a token."""

    def test_list_series(self) -> None:
        """One more than asked is read, to know whether there is a next page."""
        self.glossary.list_series.return_value = [
            SavedSeries("A", ("Other",), 3),
            SavedSeries("B", (), 0),
        ]

        response = self.client.get(
            "/v1/series?q=x&limit=1&offset=4", headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "items": [{"title": "A", "aliases": ["Other"], "term_count": 3}],
                "next_offset": 5,
            },
        )
        self.glossary.list_series.assert_called_once_with("x", 2, 4)

    def test_list_terms(self) -> None:
        """The last page has no next offset."""
        self.glossary.list_terms.return_value = [
            SavedTerm("jpn", "term", TermKind.PLACE, {"eng": "word"})
        ]

        response = self.client.get(
            "/v1/glossary-terms", params={"series": "S"}, headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "items": [
                    {
                        "source_language": "jpn",
                        "source_term": "term",
                        "kind": "place",
                        "translations": {"eng": "word"},
                    }
                ],
                "next_offset": None,
            },
        )
        self.glossary.list_terms.assert_called_once_with("S", None, 51, 0)

    def test_list_limits(self) -> None:
        """Bad pages and texts never reach the catalog."""
        for path in (
            "/v1/series?limit=0",
            "/v1/series?limit=201",
            "/v1/series?offset=-1",
            "/v1/series?offset=1000001",
            "/v1/series?q=",
            "/v1/series?q=%00",
            "/v1/glossary-terms",
            "/v1/glossary-terms?series=",
            "/v1/glossary-terms?series=%00",
            f"/v1/glossary-terms?series={'x' * 256}",
        ):
            with self.subTest(path=path):
                self.assert_problem(
                    self.client.get(path, headers=AUTHORIZATION),
                    422,
                    "invalid_request",
                )
        self.glossary.list_series.assert_not_called()
        self.glossary.list_terms.assert_not_called()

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
        """Without a token, nothing is saved or listed."""
        for path in ("/v1/series", "/v1/glossary-terms"):
            with self.subTest(path=path):
                self.assert_problem(
                    self.client.post(path, json={}), 401, "unauthenticated"
                )
                self.assert_problem(self.client.get(path), 401, "unauthenticated")
        self.glossary.save_series.assert_not_called()
        self.glossary.list_series.assert_not_called()
