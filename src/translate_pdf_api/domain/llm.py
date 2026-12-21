"""LLM credentials, and which model each processing step uses."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from .errors import ApplicationError, FieldError, ProblemCode


class LlmProvider(StrEnum):
    """Services that can be used with a single API key."""

    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    DEEPSEEK = "deepseek"
    OPENROUTER = "openrouter"
    GEMINI = "gemini"
    MISTRAL = "mistral"
    GROQ = "groq"
    XAI = "xai"
    TOGETHER_AI = "together_ai"
    FIREWORKS_AI = "fireworks_ai"
    OLLAMA = "ollama"


class LlmStep(StrEnum):
    """Steps that can use a model of their own."""

    OCR = "ocr"
    TRANSLATION = "translation"
    LAYOUT = "layout"
    FONT_SELECTION = "font_selection"


@dataclass(frozen=True)
class CredentialInput:
    """What a user enters for a credential. The key is null when left out."""

    name: str
    provider: LlmProvider
    base_url: str | None
    verify_tls: bool
    api_key: str | None

    def check(self) -> None:
        """Reject combinations that can't work or would weaken other endpoints."""
        if self.provider is LlmProvider.OLLAMA and self.base_url is None:
            raise _invalid("base_url", "Ollama needs a base URL")
        if not self.verify_tls and self.base_url is None:
            raise _invalid(
                "verify_tls", "TLS verification can only be skipped with a base URL"
            )


@dataclass(frozen=True)
class EncryptedKey:
    """An API key that only the server's encryption key can open."""

    ciphertext: bytes
    nonce: bytes
    last_four: str


@dataclass(frozen=True)
class LlmCredential:
    """A stored credential, without its key."""

    id: UUID
    name: str
    provider: LlmProvider
    base_url: str | None
    verify_tls: bool
    api_key_last_four: str | None
    created_at: datetime
    updated_at: datetime

    def requires_new_key(self, change: CredentialInput) -> bool:
        """Tell whether a change could send the stored key somewhere new."""
        return self.api_key_last_four is not None and (
            change.provider is not self.provider
            or change.base_url != self.base_url
            or (self.verify_tls and not change.verify_tls)
        )


@dataclass(frozen=True)
class StoredCredential:
    """A credential with its encrypted key, for the worker."""

    credential: LlmCredential
    key: EncryptedKey | None


@dataclass(frozen=True)
class KnownModel:
    """A chat model a provider is known to offer."""

    id: str
    supports_vision: bool
    context_window_tokens: int | None
    max_output_tokens: int | None


@dataclass(frozen=True)
class LlmStepSettings:
    """The credential and model of one step."""

    credential_id: UUID
    model: str
    context_window_tokens: int | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class LlmSettings:
    """The default model, and the steps that use something else."""

    default: LlmStepSettings
    ocr: LlmStepSettings | None = None
    translation: LlmStepSettings | None = None
    layout: LlmStepSettings | None = None
    font_selection: LlmStepSettings | None = None

    def overrides(self) -> dict[LlmStep, LlmStepSettings]:
        """Return the steps that don't use the default."""
        chosen = {
            LlmStep.OCR: self.ocr,
            LlmStep.TRANSLATION: self.translation,
            LlmStep.LAYOUT: self.layout,
            LlmStep.FONT_SELECTION: self.font_selection,
        }
        return {step: value for step, value in chosen.items() if value is not None}

    def for_step(self, step: LlmStep) -> LlmStepSettings:
        """Return what a step uses."""
        return self.overrides().get(step, self.default)

    def credential_ids(self) -> frozenset[UUID]:
        """Return every credential that is used."""
        return frozenset(
            value.credential_id for value in (self.default, *self.overrides().values())
        )


def _invalid(field: str, message: str) -> ApplicationError:
    return ApplicationError(
        ProblemCode.INVALID_REQUEST,
        "The request is invalid",
        errors=(FieldError(field, message),),
    )
