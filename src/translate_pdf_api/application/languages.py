"""Languages that documents can be in."""

from collections.abc import Sequence

from ..domain.errors import ApplicationError, FieldError, ProblemCode
from ..domain.language import Language
from .ports import LanguageCatalog


class Languages:
    """List the supported languages, and check the codes of requests."""

    def __init__(self, catalog: LanguageCatalog) -> None:
        self._catalog = catalog
        self._codes = frozenset(language.code for language in catalog.languages())

    def list(self) -> Sequence[Language]:
        """Return the supported languages, by name."""
        return self._catalog.languages()

    def check(self, field: str, code: str) -> None:
        """Raise when a language code is not supported."""
        if code not in self._codes:
            raise ApplicationError(
                ProblemCode.UNKNOWN_LANGUAGE,
                "The language is not supported",
                errors=(FieldError(field, "Not a code from GET /languages"),),
            )
