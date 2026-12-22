"""The SDK's shared data, on a real database."""

from collections.abc import Callable
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid7

from translate_pdf.sdk.v1 import TextBlock, TranslationSDK

from translate_pdf_api.adapters.outbound.translate_pdf.library import (
    SdkLibrary,
    delete_user_cache,
    machine_block,
)
from translate_pdf_api.application.ports import (
    BlockSource,
    Catalog,
    ResultCleaner,
    ResultStore,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.glossary import (
    GlossaryTerm,
    Language,
    SavedSeries,
    SavedTerm,
    TermKind,
)
from translate_pdf_api.domain.text_block import BoundingBox, MachineBlock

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

    def test_list_series(self) -> None:
        """By title, a page at a time, and found by any title."""
        self.library.save_series("Beta", ["ベータ", "Second"])
        self.library.save_series("Alpha", [])
        self.library.save_term(
            GlossaryTerm("Beta", "eng", "word", TermKind.ITEM, {"spa": "palabra"})
        )
        alpha = SavedSeries("Alpha", (), 0)
        beta = SavedSeries("Beta", ("Second", "ベータ"), 1)

        self.assertEqual(self.library.list_series(None, 10, 0), [alpha, beta])
        self.assertEqual(self.library.list_series(None, 1, 1), [beta])
        for search, expected in {
            "ALPH": [alpha],
            "second": [beta],
            "ベー": [beta],
            "%": [],
        }.items():
            with self.subTest(search=search):
                self.assertEqual(self.library.list_series(search, 10, 0), expected)

    def test_list_terms(self) -> None:
        """With all translations, and found by the term or by any of them."""
        self.library.save_series("Series", ["Alias"])
        self.library.save_series("Empty", [])
        self.library.save_term(
            GlossaryTerm(
                "Series", "es-MX", "zeta", TermKind.PLACE, {"eng": "Z", "jpn": "ゼ"}
            )
        )
        self.library.save_term(
            GlossaryTerm("Series", "jpn", "alfa", TermKind.OTHER, {"eng": "Alpha"})
        )
        alfa = SavedTerm("jpn", "alfa", TermKind.OTHER, {"eng": "Alpha"})
        zeta = SavedTerm("es-MX", "zeta", TermKind.PLACE, {"eng": "Z", "jpn": "ゼ"})

        self.assertEqual(self.library.list_terms("alias", None, 10, 0), [alfa, zeta])
        self.assertEqual(self.library.list_terms("Series", None, 1, 1), [zeta])
        self.assertEqual(self.library.list_terms("Series", "ALPHA", 10, 0), [alfa])
        self.assertEqual(self.library.list_terms("Series", "ゼ", 10, 0), [zeta])
        self.assertEqual(self.library.list_terms("Empty", None, 10, 0), [])
        self.assertIsNone(self.library.list_terms("Unknown", None, 10, 0))

    def test_cached_pdfs(self) -> None:
        """Read by their key, or gone."""
        key = self.cache_pdf(b"%PDF-result")

        self.assertEqual(self.library.load_pdf(key), b"%PDF-result")
        self.assertIsNone(self.library.load_pdf(b"0" * 32))

    def test_blocks(self) -> None:
        """One page of a stored translation, or None once it is gone."""
        block = TextBlock(2, 0, "Hello", "Hola", 1.0, 2.0, 3.0, 4.0)
        key = b"\xab" * 32

        self.assertIsNone(self.library.load_blocks(key, 1))
        with patch.object(
            TranslationSDK, "load_text_blocks", return_value=[block]
        ) as load:
            self.assertEqual(
                self.library.load_blocks(key, 2), [machine_block(block)]
            )
        load.assert_called_once_with(key.hex(), 2)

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

    def test_delete_unused(self) -> None:
        """Only results unused for longer than asked, of any user."""
        old, recent = self.cache_pdf(b"%PDF-old"), self.cache_pdf(b"%PDF-recent")
        with self.admin() as cursor:
            # Without triggers, so that the time of last use stays as set.
            cursor.execute("SET LOCAL session_replication_role = replica")
            cursor.execute(
                """
                UPDATE public.documents d SET updated_at = now() - interval '100 days'
                FROM public.processing_runs r JOIN public.text2pdf_cache c
                    ON c.run_id = r.id
                WHERE r.document_id = d.id AND c.cache_key = %s
                """,
                (old,),
            )

        deleted = self.library.delete_unused(timedelta(days=90))

        self.assertEqual(deleted, 1)
        self.assertIsNone(self.library.load_pdf(old))
        self.assertEqual(self.library.load_pdf(recent), b"%PDF-recent")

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


class MachineBlockTest(ModelTestCase):
    """An SDK block as the application sees it."""

    def test_order_counts_from_one(self) -> None:
        """Every field, and the box."""
        block = TextBlock(3, 0, "Hello", "Hola", 1.5, 2.5, 3.5, 4.5)

        self.assertEqual(
            machine_block(block),
            MachineBlock(3, 1, "Hello", "Hola", BoundingBox(1.5, 2.5, 3.5, 4.5)),
        )


class LibraryPortTest(ModelTestCase):
    """The adapter follows its ports."""

    def test_ports(self) -> None:
        """Catalog and results."""
        self.assert_implements(SdkLibrary, Catalog)
        self.assert_implements(SdkLibrary, ResultStore)
        self.assert_implements(SdkLibrary, ResultCleaner)
        self.assert_implements(SdkLibrary, BlockSource)
