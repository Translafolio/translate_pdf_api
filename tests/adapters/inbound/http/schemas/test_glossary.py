"""Bodies about series and terms."""

from translate_pdf_api.adapters.inbound.http.schemas.glossary import (
    GlossaryTermBody,
    LanguageBody,
    SeriesBody,
)
from translate_pdf_api.domain.glossary import GlossaryTerm, TermKind

from .....support.schemas import SchemaTestCase

_TERM = {
    "series": "S",
    "source_language": "eng",
    "source_term": "term",
    "translations": {"es": "palabra"},
}


class SeriesBodyTest(SchemaTestCase):
    """A title and up to 50 others."""

    def test_limits(self) -> None:
        """Each is a name."""
        self.assert_fields(SeriesBody, ["title"], {"aliases": []})
        self.assert_accepts(SeriesBody, {"title": "a"}, "aliases", [], ["b"] * 50)
        self.assert_refuses(SeriesBody, {"title": "a"}, "aliases", ["b"] * 51, [""])
        self.assert_refuses(SeriesBody, {}, "title", "", "a" * 256)


class GlossaryTermBodyTest(SchemaTestCase):
    """A term with 1 to 60 translations."""

    def test_fields(self) -> None:
        """The kind has a default."""
        self.assert_fields(
            GlossaryTermBody,
            ["series", "source_language", "source_term", "translations"],
            {"kind": TermKind.OTHER},
        )

    def test_limits(self) -> None:
        """Translations are names too."""
        full = {f"a{n:02}": "b" for n in range(60)}
        self.assert_accepts(GlossaryTermBody, _TERM, "translations", full)
        self.assert_refuses(
            GlossaryTermBody,
            _TERM,
            "translations",
            {},
            full | {"more": "b"},
            {"es": ""},
            {"es": "a" * 256},
        )
        self.assert_refuses(GlossaryTermBody, _TERM, "kind", "planet")

    def test_to_domain(self) -> None:
        """Every field of the term."""
        body = GlossaryTermBody.model_validate_json(
            '{"series": "S", "source_language": "eng", "source_term": "term",'
            ' "kind": "place", "translations": {"es": "palabra"}}'
        )

        self.assertEqual(
            body.to_domain(),
            GlossaryTerm("S", "eng", "term", TermKind.PLACE, {"es": "palabra"}),
        )


class LanguageBodyTest(SchemaTestCase):
    """A supported language."""

    def test_fields(self) -> None:
        """Code and name."""
        self.assert_fields(LanguageBody, ["code", "name"], {})
