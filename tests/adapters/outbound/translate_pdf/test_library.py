"""The SDK's shared data, on a real database."""

from collections.abc import Callable
from unittest.mock import patch
from uuid import uuid7

from translate_pdf.sdk.v1 import TranslationSDK

from translate_pdf_api.adapters.outbound.translate_pdf.library import (
    SdkLibrary,
    delete_user_cache,
)
from translate_pdf_api.application.ports import Catalog, ResultStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.glossary import GlossaryTerm, Language, TermKind

from ....support.database import DatabaseTestCase
from ....support.models import ModelTestCase


class LibraryTest(DatabaseTestCase):
    """Languages, series, terms and cached PDFs."""

    def setUp(self) -> None:
        """Create the library."""
        super().setUp()
        self.library = SdkLibrary(self.database)

    def test_languages(self) -> None:
        """Sorted by name, with readable variants."""
        languages = self.library.languages()

        names = [language.name for language in languages]
        self.assertEqual(names, sorted(names))
        for language in (
            Language("eng", "English"),
            Language("es-MX", "Spanish (Mexico)"),
        ):
            self.assertIn(language, languages)

    def test_series_and_terms(self) -> None:
        """Saved in the SDK's tables."""
        self.library.save_series("Series", ["Alias"])
        self.library.save_term(
            GlossaryTerm("Series", "eng", "word", TermKind.PLACE, {"es-MX": "palabra"})
        )

        self.assertEqual(self.value("SELECT count(*) FROM public.series"), 1)
        self.assertGreater(
            int(str(self.value("SELECT count(*) FROM public.glossary_terms"))), 0
        )

    def test_cached_pdfs(self) -> None:
        """Read by their key, or gone."""
        key = self.cache_pdf(b"%PDF-result")

        self.assertEqual(self.library.load_pdf(key), b"%PDF-result")
        self.assertIsNone(self.library.load_pdf(b"0" * 32))

    def test_delete_user_cache(self) -> None:
        """In the caller's transaction, which it does not commit."""
        user_id = uuid7()
        key = self.cache_pdf(b"%PDF-result")
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE public.documents SET cache_scope = %s", (str(user_id),)
            )

        with self.assertRaises(KeyError), self.database.connection() as connection:
            delete_user_cache(connection, user_id)
            raise KeyError
        self.assertIsNotNone(self.library.load_pdf(key))
        with self.database.connection() as connection:
            delete_user_cache(connection, user_id)

        self.assertIsNone(self.library.load_pdf(key))

    def test_refused_values(self) -> None:
        """A value the SDK refuses is an invalid request."""
        term = GlossaryTerm("S", "eng", "word", TermKind.OTHER, {"es-MX": "a"})
        with (
            patch.object(TranslationSDK, "save_series", side_effect=ValueError),
            patch.object(
                TranslationSDK, "save_glossary_term", side_effect=ValueError
            ),
        ):
            calls: dict[str, Callable[[], object]] = {
                "series": lambda: self.library.save_series("a", []),
                "term": lambda: self.library.save_term(term),
            }
            for name, call in calls.items():
                with self.subTest(name=name):
                    with self.assertRaises(ApplicationError) as caught:
                        call()
                    self.assertEqual(
                        caught.exception.code, ProblemCode.INVALID_REQUEST
                    )


class LibraryPortTest(ModelTestCase):
    """The adapter follows its ports."""

    def test_ports(self) -> None:
        """Catalog and results."""
        self.assert_implements(SdkLibrary, Catalog)
        self.assert_implements(SdkLibrary, ResultStore)
