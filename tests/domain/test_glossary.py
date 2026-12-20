"""Languages and glossary terms."""

from collections.abc import Mapping

from translate_pdf_api.domain.glossary import GlossaryTerm, Language, TermKind

from ..support.models import ModelTestCase


class GlossaryModelsTest(ModelTestCase):
    """The shape of the models."""

    def test_term_kinds(self) -> None:
        """The kinds the SDK knows."""
        self.assertEqual(
            [kind.value for kind in TermKind],
            ["character", "place", "organization", "technique", "item", "other"],
        )

    def test_glossary_term(self) -> None:
        """A term and its translations."""
        self.assert_dataclass(
            GlossaryTerm,
            {
                "series": str,
                "source_language": str,
                "source_term": str,
                "kind": TermKind,
                "translations": Mapping[str, str],
            },
        )

    def test_language(self) -> None:
        """A language has a code and a name."""
        self.assert_dataclass(Language, {"code": str, "name": str})
