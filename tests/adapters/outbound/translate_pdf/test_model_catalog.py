"""The SDK's catalogue of chat models."""

from unittest.mock import patch

from translate_pdf.sdk.v1 import KnownModel as SdkModel

from translate_pdf_api.adapters.outbound.translate_pdf import model_catalog
from translate_pdf_api.adapters.outbound.translate_pdf.model_catalog import (
    SdkModelCatalog,
)
from translate_pdf_api.application.ports import ModelCatalog
from translate_pdf_api.domain.llm import KnownModel, LlmProvider

from ....support.models import ModelTestCase


class SdkModelCatalogTest(ModelTestCase):
    """Names to suggest for each provider."""

    def test_models(self) -> None:
        """Every field, in the SDK's order, asked for by the SDK's provider name."""
        found = (SdkModel("a", True, 100, 10), SdkModel("b", False, None, None))

        with patch.object(model_catalog, "known_models", return_value=found) as known:
            models = SdkModelCatalog().models(LlmProvider.TOGETHER_AI)

        known.assert_called_once_with("together_ai")
        self.assertEqual(
            models, (KnownModel("a", True, 100, 10), KnownModel("b", False, None, None))
        )

    def test_every_provider(self) -> None:
        """The installed catalogue lists each one under the API's name, sorted."""
        for provider in LlmProvider:
            with self.subTest(provider=provider):
                names = [model.id for model in SdkModelCatalog().models(provider)]

                self.assertTrue(names)
                self.assertEqual(names, sorted(set(names)))

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(SdkModelCatalog, ModelCatalog)
