"""Bodies about languages, series and glossary terms."""

from typing import Annotated

from pydantic import Field

from .....domain.glossary import GlossaryTerm, TermKind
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


class LanguageBody(Schema):
    """A supported language."""

    code: str
    name: str
