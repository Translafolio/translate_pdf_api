"""LLM credentials and settings."""

from datetime import datetime
from uuid import UUID, uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.llm import (
    CredentialInput,
    EncryptedKey,
    KnownModel,
    LlmCredential,
    LlmProvider,
    LlmSettings,
    LlmStep,
    LlmStepSettings,
    StoredCredential,
)

from ..support.factories import credential
from ..support.models import ModelTestCase

_URL = "https://llm.example.com"


def _input(
    provider: LlmProvider = LlmProvider.OPENAI,
    base_url: str | None = None,
    verify_tls: bool = True,
) -> CredentialInput:
    return CredentialInput("main", provider, base_url, verify_tls, None)


class LlmModelsTest(ModelTestCase):
    """The shape of the models."""

    def test_providers_and_steps(self) -> None:
        """Both are stored in the database under these values."""
        self.assertEqual(
            [provider.value for provider in LlmProvider],
            [
                "openai",
                "anthropic",
                "deepseek",
                "openrouter",
                "gemini",
                "mistral",
                "groq",
                "xai",
                "together_ai",
                "fireworks_ai",
                "ollama",
            ],
        )
        self.assertEqual(
            [step.value for step in LlmStep],
            ["ocr", "translation", "layout", "font_selection"],
        )

    def test_credentials(self) -> None:
        """What is entered, encrypted and stored."""
        self.assert_dataclass(
            CredentialInput,
            {
                "name": str,
                "provider": LlmProvider,
                "base_url": str | None,
                "verify_tls": bool,
                "api_key": str | None,
            },
        )
        self.assert_dataclass(
            EncryptedKey, {"ciphertext": bytes, "nonce": bytes, "last_four": str}
        )
        self.assert_dataclass(
            LlmCredential,
            {
                "id": UUID,
                "name": str,
                "provider": LlmProvider,
                "base_url": str | None,
                "verify_tls": bool,
                "api_key_last_four": str | None,
                "created_at": datetime,
                "updated_at": datetime,
            },
        )
        self.assert_dataclass(
            StoredCredential,
            {"credential": LlmCredential, "key": EncryptedKey | None},
        )

    def test_known_model(self) -> None:
        """A suggestion, whose limits may be unknown."""
        self.assert_dataclass(
            KnownModel,
            {
                "id": str,
                "supports_vision": bool,
                "context_window_tokens": int | None,
                "max_output_tokens": int | None,
            },
        )

    def test_settings(self) -> None:
        """A default, and one optional entry for each step."""
        self.assert_dataclass(
            LlmStepSettings,
            {
                "credential_id": UUID,
                "model": str,
                "context_window_tokens": int | None,
                "max_output_tokens": int | None,
            },
            {"context_window_tokens": None, "max_output_tokens": None},
        )
        optional = LlmStepSettings | None
        self.assert_dataclass(
            LlmSettings,
            {"default": LlmStepSettings} | {step.value: optional for step in LlmStep},
            {step.value: None for step in LlmStep},
        )


class CredentialInputTest(ModelTestCase):
    """Combinations that are refused."""

    def test_accepted(self) -> None:
        """Ollama with a URL, and skipped TLS checks with one."""
        _input().check()
        _input(LlmProvider.OLLAMA, _URL).check()
        _input(base_url=_URL, verify_tls=False).check()

    def test_refused(self) -> None:
        """Each names the field that is wrong."""
        cases = {
            "base_url": _input(LlmProvider.OLLAMA),
            "verify_tls": _input(verify_tls=False),
        }
        for field, value in cases.items():
            with self.subTest(field=field), self.assertRaises(ApplicationError) as caught:
                value.check()
            self.assertEqual(caught.exception.code, ProblemCode.INVALID_REQUEST)
            self.assertEqual(caught.exception.errors[0].field, field)


class NewKeyTest(ModelTestCase):
    """A stored key is never sent to a new place."""

    def test_same_endpoint(self) -> None:
        """A new name keeps the key, and so does stricter TLS."""
        stored = credential(base_url=_URL, verify_tls=False)

        self.assertFalse(stored.requires_new_key(_input(base_url=_URL, verify_tls=False)))
        self.assertFalse(stored.requires_new_key(_input(base_url=_URL)))

    def test_new_endpoint(self) -> None:
        """Another provider, another URL or weaker TLS need the key again."""
        stored = credential(base_url=_URL)
        for change in (
            _input(LlmProvider.ANTHROPIC, _URL),
            _input(base_url="https://other.example.com"),
            _input(base_url=_URL, verify_tls=False),
        ):
            with self.subTest(change=change):
                self.assertTrue(stored.requires_new_key(change))

    def test_without_a_key(self) -> None:
        """There is nothing to protect."""
        stored = credential(last_four=None)

        self.assertFalse(stored.requires_new_key(_input(LlmProvider.ANTHROPIC)))


class SettingsTest(ModelTestCase):
    """Steps fall back to the default."""

    def test_overrides(self) -> None:
        """Only the steps with settings of their own are listed."""
        default = LlmStepSettings(uuid7(), "default")
        ocr = LlmStepSettings(uuid7(), "ocr")
        settings = LlmSettings(default, ocr=ocr)

        self.assertEqual(settings.overrides(), {LlmStep.OCR: ocr})
        self.assertEqual(settings.for_step(LlmStep.OCR), ocr)
        self.assertEqual(settings.for_step(LlmStep.LAYOUT), default)
        self.assertEqual(
            settings.credential_ids(), {default.credential_id, ocr.credential_id}
        )

    def test_every_step(self) -> None:
        """Each field is the settings of the step with its name."""
        steps = {step: LlmStepSettings(uuid7(), step.value) for step in LlmStep}
        settings = LlmSettings(
            steps[LlmStep.OCR],
            steps[LlmStep.OCR],
            steps[LlmStep.TRANSLATION],
            steps[LlmStep.LAYOUT],
            steps[LlmStep.FONT_SELECTION],
        )

        self.assertEqual(settings.overrides(), steps)
