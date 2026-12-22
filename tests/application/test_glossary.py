"""Languages, series and terms."""

import unittest
from unittest.mock import Mock

from translate_pdf_api.application.glossary import Glossary
from translate_pdf_api.application.ports import Catalog
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.glossary import (
    GlossaryTerm,
    Language,
    SavedSeries,
    SavedTerm,
    TermKind,
)


class GlossaryTest(unittest.TestCase):
    """A catalog with two languages."""

    def setUp(self) -> None:
        """Replace the catalog."""
        self.catalog = Mock(spec=Catalog)
        self.languages = (Language("eng", "English"), Language("jpn", "Japanese"))
        self.catalog.languages.return_value = self.languages
        self.glossary = Glossary(self.catalog)

    def _term(self, source: str, target: str) -> GlossaryTerm:
        return GlossaryTerm("S", source, "term", TermKind.ITEM, {target: "word"})

    def test_languages(self) -> None:
        """They come from the catalog."""
        self.assertEqual(self.glossary.languages(), self.languages)
        self.glossary.check_language("field", "jpn")

    def test_unknown_language(self) -> None:
        """The error names the field."""
        with self.assertRaises(ApplicationError) as caught:
            self.glossary.check_language("source_language", "xx")

        self.assertEqual(caught.exception.code, ProblemCode.UNKNOWN_LANGUAGE)
        self.assertEqual(caught.exception.errors[0].field, "source_language")

    def test_list_series(self) -> None:
        """The page comes from the catalog."""
        page = [SavedSeries("Title", ["Other"], 2)]
        self.catalog.list_series.return_value = page

        self.assertEqual(self.glossary.list_series("title", 10, 20), page)
        self.catalog.list_series.assert_called_once_with("title", 10, 20)

    def test_list_terms(self) -> None:
        """A series without terms is not one that is unknown."""
        term = SavedTerm("eng", "word", TermKind.ITEM, {"jpn": "word"})
        for page in ([term], []):
            with self.subTest(page=page):
                self.catalog.list_terms.return_value = page
                self.assertEqual(self.glossary.list_terms("S", None, 10, 20), page)
                self.catalog.list_terms.assert_called_with("S", None, 10, 20)

        self.catalog.list_terms.return_value = None
        with self.assertRaises(ApplicationError) as caught:
            self.glossary.list_terms("S", None, 10, 20)
        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)

    def test_save_series(self) -> None:
        """Titles are passed on."""
        self.glossary.save_series("Title", ["Other"])

        self.catalog.save_series.assert_called_once_with("Title", ["Other"])

    def test_save_term(self) -> None:
        """A term with known languages is saved."""
        term = self._term("eng", "jpn")

        self.glossary.save_term(term)

        self.catalog.save_term.assert_called_once_with(term)

    def test_save_term_with_an_unknown_language(self) -> None:
        """Neither the source nor a translation may be unknown."""
        cases = {
            "source_language": self._term("xx", "jpn"),
            "translations": self._term("eng", "xx"),
        }
        for field, term in cases.items():
            with self.subTest(field=field):
                with self.assertRaises(ApplicationError) as caught:
                    self.glossary.save_term(term)
                self.assertEqual(caught.exception.errors[0].field, field)
        self.catalog.save_term.assert_not_called()
