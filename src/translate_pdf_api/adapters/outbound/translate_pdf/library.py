"""The SDK's shared data: languages, series, glossaries and translated PDFs."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID

from psycopg2.extensions import connection as Connection
from translate_pdf.sdk.v1 import (
    ConnectionProvider,
    GlossaryTermKind,
    TextBlock,
    TranslationSDK,
)
from translate_pdf.sdk.v1 import Language as SdkLanguage

from ....domain.errors import ApplicationError, ProblemCode
from ....domain.glossary import (
    GlossaryTerm,
    Language,
    SavedSeries,
    SavedTerm,
    TermKind,
)
from ....domain.text_block import BoundingBox, MachineBlock


class SdkLibrary:
    """Read and extend what the SDK keeps for everyone."""

    def __init__(self, database: ConnectionProvider) -> None:
        self._sdk = TranslationSDK(database)
        self._languages = tuple(
            sorted(
                (Language(value.value, _language_name(value)) for value in SdkLanguage),
                key=lambda language: language.name,
            )
        )

    def languages(self) -> Sequence[Language]:
        """Return the supported languages, by name."""
        return self._languages

    def list_series(
        self, search: str | None, limit: int, offset: int
    ) -> list[SavedSeries]:
        """Return the series by title, or those with a text in any title."""
        return [
            SavedSeries(entry.title, entry.aliases, entry.term_count)
            for entry in self._sdk.list_series(search, limit, offset)
        ]

    def list_terms(
        self, series: str, search: str | None, limit: int, offset: int
    ) -> list[SavedTerm] | None:
        """Return terms of a series, or None when it is not registered."""
        entries = self._sdk.list_glossary_terms(series, search, limit, offset)
        if entries is None:
            return None
        return [
            SavedTerm(
                source_language=entry.source_language,
                source_term=entry.source_term,
                kind=TermKind[entry.kind.name],
                translations=entry.translations,
            )
            for entry in entries
        ]

    def save_series(self, title: str, aliases: Sequence[str]) -> None:
        """Register a series, or add titles to one."""
        with _refusals():
            self._sdk.save_series(title, aliases)

    def save_term(self, term: GlossaryTerm) -> None:
        """Save a term and its translations."""
        source_language = SdkLanguage(term.source_language)
        translations = {
            SdkLanguage(code): text for code, text in term.translations.items()
        }
        kind = GlossaryTermKind[term.kind.name]
        with _refusals():
            self._sdk.save_glossary_term(
                term.series, source_language, term.source_term, translations, kind
            )

    def load_pdf(self, cache_key: bytes) -> bytes | None:
        """Return a translated PDF, or None when it is gone."""
        return self._sdk.load_pdf(cache_key.hex())

    def load_blocks(self, cache_key: bytes, page: int) -> list[MachineBlock] | None:
        """Return one page's text blocks of a translated PDF, or None when gone."""
        blocks = self._sdk.load_text_blocks(cache_key.hex(), page)
        return None if blocks is None else [machine_block(block) for block in blocks]

    def delete_unused(self, unused_for: timedelta) -> int:
        """Delete the results of every user that were unused for this long."""
        return self._sdk.delete_unused_cache(unused_for)


class _OpenTransaction:
    """Let the SDK work in a transaction that its caller commits."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """Lend the connection and leave its transaction open."""
        yield self._connection


def delete_user_cache(connection: Connection, user_id: UUID) -> None:
    """Delete all that runs of a user stored, as part of an open transaction."""
    TranslationSDK(_OpenTransaction(connection)).delete_cache_scope(str(user_id))


def machine_block(block: TextBlock) -> MachineBlock:
    """Describe an SDK block. Its order counts from 1, where the SDK's index is 0."""
    return MachineBlock(
        page=block.page,
        order=block.index + 1,
        source_text=block.source_text,
        translated_text=block.translation,
        bbox=BoundingBox(block.x, block.y, block.width, block.height),
    )


@contextmanager
def _refusals() -> Iterator[None]:
    """Report values that the SDK refuses as an invalid request."""
    try:
        yield
    except ValueError:
        raise ApplicationError(
            ProblemCode.INVALID_REQUEST, "A name or term can't be used"
        ) from None


def _language_name(language: SdkLanguage) -> str:
    """Turn SPANISH_MEXICO into "Spanish (Mexico)"."""
    name, _, variant = language.name.partition("_")
    if not variant:
        return name.capitalize()
    return f"{name.capitalize()} ({variant.replace('_', ' ').title()})"
