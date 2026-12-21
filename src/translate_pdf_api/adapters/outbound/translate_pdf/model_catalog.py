"""The SDK's catalogue of chat models, from the copy of LiteLLM it installs."""

from collections.abc import Sequence

from translate_pdf.sdk.v1 import known_models

from ....domain.llm import KnownModel, LlmProvider


class SdkModelCatalog:
    """Suggest model names. The catalogue changes only with the installed SDK."""

    def models(self, provider: LlmProvider) -> Sequence[KnownModel]:
        """Return the provider's known chat models, by name."""
        return tuple(
            KnownModel(
                id=model.id,
                supports_vision=model.supports_vision,
                context_window_tokens=model.max_input_tokens,
                max_output_tokens=model.max_output_tokens,
            )
            for model in known_models(provider.value)
        )
