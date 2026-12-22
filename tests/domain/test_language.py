"""Languages that documents can be in."""

from translate_pdf_api.domain.language import Language

from ..support.models import ModelTestCase


class LanguageTest(ModelTestCase):
    """The shape of the model."""

    def test_language(self) -> None:
        """A language has a code and a name."""
        self.assert_dataclass(Language, {"code": str, "name": str})
