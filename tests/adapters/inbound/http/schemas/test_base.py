"""What all bodies share."""

from translate_pdf_api.adapters.inbound.http.schemas.base import (
    LanguageCode,
    Name,
    Schema,
)

from .....support.schemas import SchemaTestCase


class _Body(Schema):
    name: Name = "a"
    language: LanguageCode = "en"


class BaseSchemaTest(SchemaTestCase):
    """Names, language codes and strictness."""

    def test_config(self) -> None:
        """No unknown fields, and no input in errors."""
        self.assertEqual(Schema.model_config["extra"], "forbid")
        self.assertTrue(Schema.model_config["hide_input_in_errors"])

    def test_name(self) -> None:
        """1 to 255 characters after trimming, without control characters."""
        self.assert_accepts(_Body, {}, "name", "a" * 255, "  b  ")
        self.assert_refuses(
            _Body, {}, "name", "", "   ", "a" * 256, "a\x00b", "a\ud800"
        )
        self.assertEqual(_Body(name="  b  ").name, "b")

    def test_language(self) -> None:
        """2 to 35 characters."""
        self.assert_accepts(_Body, {}, "language", "en", "a" * 35, " eng ")
        self.assert_refuses(_Body, {}, "language", "a", " a ", "a" * 36, "e\tn")
