"""Languages, series and glossary terms, shared by all users."""

from collections.abc import Mapping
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
class Language:
    """A supported language."""

    code: str
    name: str
