"""Languages, series and glossary terms, shared by all users."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum


class TermKind(StrEnum):
    """What a glossary term names."""

    CHARACTER = "character"
    PLACE = "place"
    ORGANIZATION = "organization"
    TECHNIQUE = "technique"
    ITEM = "item"
    OTHER = "other"


@dataclass(frozen=True)
class GlossaryTerm:
    """A term of a series and its translation by language code."""

    series: str
    source_language: str
    source_term: str
    kind: TermKind
    translations: Mapping[str, str]


@dataclass(frozen=True)
class SavedSeries:
    """A registered series, its other titles and the size of its glossary."""

    title: str
    aliases: Sequence[str]
    term_count: int


@dataclass(frozen=True)
class SavedTerm:
    """A term as listed under its series."""

    source_language: str
    source_term: str
    kind: TermKind
    translations: Mapping[str, str]


@dataclass(frozen=True)
class Language:
    """A supported language."""

    code: str
    name: str
