"""Languages that documents can be in."""

import unittest
from unittest.mock import Mock

from translate_pdf_api.application.languages import Languages
from translate_pdf_api.application.ports import LanguageCatalog
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.language import Language


class LanguagesTest(unittest.TestCase):
    """A catalog with two languages."""

    def setUp(self) -> None:
        """Replace the catalog."""
        self.catalog = Mock(spec=LanguageCatalog)
        self.supported = (Language("eng", "English"), Language("jpn", "Japanese"))
        self.catalog.languages.return_value = self.supported
        self.languages = Languages(self.catalog)

    def test_languages(self) -> None:
        """They come from the catalog."""
        self.assertEqual(self.languages.list(), self.supported)
        self.languages.check("field", "jpn")

    def test_unknown_language(self) -> None:
        """The error names the field."""
        with self.assertRaises(ApplicationError) as caught:
            self.languages.check("source_language", "xx")

        self.assertEqual(caught.exception.code, ProblemCode.UNKNOWN_LANGUAGE)
        self.assertEqual(caught.exception.errors[0].field, "source_language")
