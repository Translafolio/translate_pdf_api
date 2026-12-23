"""Body of a language."""

from translate_pdf_api.adapters.inbound.http.schemas.language import LanguageBody

from .....support.schemas import SchemaTestCase


class LanguageBodyTest(SchemaTestCase):
    """A supported language."""

    def test_fields(self) -> None:
        """Code and name."""
        self.assert_fields(LanguageBody, ["code", "name"], {})
