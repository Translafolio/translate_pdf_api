"""Bodies about languages, series and glossary terms."""

from typing import Annotated, Self

from pydantic import Field

from .....domain.glossary import GlossaryTerm, SavedSeries, SavedTerm, TermKind
from .base import LanguageCode, Name, Schema


class SeriesBody(Schema):
    """A series and other titles it is known by."""

    title: Name
    aliases: list[Name] = Field(default=[], min_length=0, max_length=50)


class GlossaryTermBody(Schema):
    """A term and its translations."""

    series: Name
    source_language: LanguageCode
    source_term: Name
    kind: TermKind = TermKind.OTHER
    translations: Annotated[dict[str, Name], Field(min_length=1, max_length=60)]

    def to_domain(self) -> GlossaryTerm:
        """Build the term."""
        return GlossaryTerm(
            series=self.series,
            source_language=self.source_language,
            source_term=self.source_term,
            kind=self.kind,
            translations=self.translations,
        )


class SavedSeriesBody(Schema):
    """A registered series."""

    title: str
    aliases: list[str]
    term_count: int

    @classmethod
    def from_domain(cls, series: SavedSeries) -> Self:
        """Describe a series."""
        return cls(
            title=series.title,
            aliases=list(series.aliases),
            term_count=series.term_count,
        )


class SeriesPageBody(Schema):
    """One page of series."""

    items: list[SavedSeriesBody]
    next_offset: int | None


class SavedGlossaryTermBody(Schema):
    """A term of a series."""

    source_language: str
    source_term: str
    kind: TermKind
    translations: dict[str, str]

    @classmethod
    def from_domain(cls, term: SavedTerm) -> Self:
        """Describe a term."""
        return cls(
            source_language=term.source_language,
            source_term=term.source_term,
            kind=term.kind,
            translations=dict(term.translations),
        )


class GlossaryTermPageBody(Schema):
    """One page of terms."""

    items: list[SavedGlossaryTermBody]
    next_offset: int | None


class LanguageBody(Schema):
    """A supported language."""

    code: str
    name: str
