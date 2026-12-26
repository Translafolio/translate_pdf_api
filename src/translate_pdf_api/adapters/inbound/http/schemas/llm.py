"""Bodies about LLM credentials and settings."""

from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StringConstraints, model_validator

from .....domain.llm import (
    CredentialInput,
    KnownModel,
    LlmCredential,
    LlmProvider,
    LlmSettings,
    LlmStepSettings,
)
from .base import NO_CONTROL_CHARACTERS, Schema

_PRINTABLE_ASCII = r"^[\x21-\x7E]+$"

type Tokens = Annotated[StrictInt, Field(ge=1, le=100_000_000)]


class ConnectionResultBody(Schema):
    """Connection status and selectable Ollama tags."""

    connected: bool
    models: list[
        Annotated[str, Field(min_length=1, max_length=80, pattern=_PRINTABLE_ASCII)]
    ]


class CredentialInputBody(Schema):
    """A credential to store."""

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
        NO_CONTROL_CHARACTERS,
    ]
    provider: LlmProvider
    base_url: (
        Annotated[str, Field(min_length=8, max_length=2048), NO_CONTROL_CHARACTERS]
        | None
    ) = None
    verify_tls: StrictBool = True
    api_key: (
        Annotated[
            str,
            Field(
                min_length=1,
                max_length=1000,
                pattern=_PRINTABLE_ASCII,
                json_schema_extra={"format": "password"},
            ),
        ]
        | None
    ) = Field(default=None, repr=False)

    def to_domain(self) -> CredentialInput:
        """Build the credential."""
        return CredentialInput(
            name=self.name,
            provider=self.provider,
            base_url=self.base_url,
            verify_tls=self.verify_tls,
            api_key=self.api_key,
        )


class CredentialBody(Schema):
    """A stored credential, without its key."""

    id: UUID
    name: str
    provider: LlmProvider
    base_url: str | None
    verify_tls: bool
    api_key_last_four: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, credential: LlmCredential) -> Self:
        """Describe a credential."""
        return cls(
            id=credential.id,
            name=credential.name,
            provider=credential.provider,
            base_url=credential.base_url,
            verify_tls=credential.verify_tls,
            api_key_last_four=credential.api_key_last_four,
            created_at=credential.created_at,
            updated_at=credential.updated_at,
        )


class StepSettingsBody(Schema):
    """The credential and model of one step."""

    credential_id: UUID
    model: Annotated[str, Field(min_length=1, max_length=80, pattern=_PRINTABLE_ASCII)]
    context_window_tokens: Tokens | None = None
    max_output_tokens: Tokens | None = None

    @model_validator(mode="after")
    def _check_room_for_input(self) -> Self:
        if (
            self.context_window_tokens is not None
            and self.max_output_tokens is not None
            and self.context_window_tokens <= self.max_output_tokens
        ):
            raise ValueError(
                "max_output_tokens must be less than context_window_tokens"
            )
        return self

    def to_domain(self) -> LlmStepSettings:
        """Build the settings of the step."""
        return LlmStepSettings(
            credential_id=self.credential_id,
            model=self.model,
            context_window_tokens=self.context_window_tokens,
            max_output_tokens=self.max_output_tokens,
        )

    @classmethod
    def from_domain(cls, settings: LlmStepSettings) -> Self:
        """Describe the settings of a step."""
        return cls(
            credential_id=settings.credential_id,
            model=settings.model,
            context_window_tokens=settings.context_window_tokens,
            max_output_tokens=settings.max_output_tokens,
        )


class SettingsBody(Schema):
    """The default model, and the steps that use something else."""

    default: StepSettingsBody
    ocr: StepSettingsBody | None = None
    translation: StepSettingsBody | None = None
    layout: StepSettingsBody | None = None
    font_selection: StepSettingsBody | None = None

    def to_domain(self) -> LlmSettings:
        """Build the settings."""
        return LlmSettings(
            default=self.default.to_domain(),
            ocr=_step_to_domain(self.ocr),
            translation=_step_to_domain(self.translation),
            layout=_step_to_domain(self.layout),
            font_selection=_step_to_domain(self.font_selection),
        )

    @classmethod
    def from_domain(cls, settings: LlmSettings) -> Self:
        """Describe the settings."""
        return cls(
            default=StepSettingsBody.from_domain(settings.default),
            ocr=_step_from_domain(settings.ocr),
            translation=_step_from_domain(settings.translation),
            layout=_step_from_domain(settings.layout),
            font_selection=_step_from_domain(settings.font_selection),
        )


def _step_to_domain(body: StepSettingsBody | None) -> LlmStepSettings | None:
    return None if body is None else body.to_domain()


def _step_from_domain(settings: LlmStepSettings | None) -> StepSettingsBody | None:
    return None if settings is None else StepSettingsBody.from_domain(settings)


class KnownModelBody(Schema):
    """A chat model the catalogue lists for a provider."""

    id: str
    supports_vision: bool
    context_window_tokens: int | None
    max_output_tokens: int | None

    @classmethod
    def from_domain(cls, model: KnownModel) -> Self:
        """Describe a known model."""
        return cls(
            id=model.id,
            supports_vision=model.supports_vision,
            context_window_tokens=model.context_window_tokens,
            max_output_tokens=model.max_output_tokens,
        )
