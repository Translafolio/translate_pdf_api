"""Body of a language."""

from .base import Schema


class LanguageBody(Schema):
    """A supported language."""

    code: str
    name: str
