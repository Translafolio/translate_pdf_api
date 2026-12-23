"""Languages that documents can be in."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    """A supported language."""

    code: str
    name: str
