"""Languages, series and glossary terms."""

from collections.abc import Sequence

from ..domain.errors import ApplicationError, FieldError, ProblemCode
from ..domain.glossary import GlossaryTerm, Language
from .ports import Catalog


class Glossary:
    """Read the languages and extend the shared glossaries."""

    def __init__(self, catalog: Catalog) -> None:
        self._catalog = catalog
        self._codes = frozenset(language.code for language in catalog.languages())

    def languages(self) -> Sequence[Language]:
        """Return the supported languages, by name."""
        return self._catalog.languages()

    def check_language(self, field: str, code: str) -> None:
        """Raise when a language code is not supported."""
        if code not in self._codes:
            raise ApplicationError(
                ProblemCode.UNKNOWN_LANGUAGE,
                "The language is not supported",
                errors=(FieldError(field, "Not a code from GET /languages"),),
            )

    def save_series(self, title: str, aliases: Sequence[str]) -> None:
        """Register a series, or add titles to one."""
        self._catalog.save_series(title, aliases)

    def save_term(self, term: GlossaryTerm) -> None:
        """Save a term and its translations."""
        self.check_language("source_language", term.source_language)
        for code in term.translations:
            self.check_language("translations", code)
        self._catalog.save_term(term)
