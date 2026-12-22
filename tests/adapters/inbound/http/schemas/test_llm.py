"""Bodies about credentials and settings."""

from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.llm import (
    CredentialBody,
    CredentialInputBody,
    KnownModelBody,
    SettingsBody,
    StepSettingsBody,
)
from translate_pdf_api.domain.llm import (
    CredentialInput,
    KnownModel,
    LlmProvider,
    LlmSettings,
    LlmStep,
    LlmStepSettings,
)

from .....support.factories import credential
from .....support.schemas import SchemaTestCase

_INPUT = {"name": "n", "provider": "openai"}
_STEP = {"credential_id": str(uuid7()), "model": "m"}


class CredentialInputBodyTest(SchemaTestCase):
    """What can be entered."""

    def test_fields(self) -> None:
        """Only a name and a provider are needed."""
        self.assert_fields(
            CredentialInputBody,
            ["name", "provider"],
            {"base_url": None, "verify_tls": True, "api_key": None},
        )

    def test_limits(self) -> None:
        """Sizes and characters."""
        body = CredentialInputBody
        self.assert_accepts(body, _INPUT, "name", "a" * 100, " b ")
        self.assert_refuses(body, _INPUT, "name", "", " ", "a" * 101, "a\x00")
        self.assert_refuses(body, _INPUT, "provider", "unknown")
        self.assert_accepts(body, _INPUT, "base_url", None, "a" * 8, "a" * 2048)
        self.assert_refuses(
            body, _INPUT, "base_url", "a" * 7, "a" * 2049, "https://a\n"
        )
        self.assert_accepts(body, _INPUT, "api_key", None, "!", "~" * 1000)
        self.assert_refuses(
            body, _INPUT, "api_key", "", "a" * 1001, "a b", "ñ", "a\n"
        )
        self.assert_refuses(body, _INPUT, "verify_tls", None)

    def test_strict_boolean(self) -> None:
        """A string does not turn TLS verification off."""
        with self.assertRaises(ValueError):
            CredentialInputBody.model_validate(_INPUT | {"verify_tls": "false"})

    def test_to_domain(self) -> None:
        """Every field, and the key stays out of representations."""
        body = CredentialInputBody(
            name="n",
            provider=LlmProvider.OLLAMA,
            base_url="http://ollama",
            verify_tls=False,
            api_key="secret",
        )

        self.assertEqual(
            body.to_domain(),
            CredentialInput("n", LlmProvider.OLLAMA, "http://ollama", False, "secret"),
        )
        self.assertNotIn("secret", repr(body))


class CredentialBodyTest(SchemaTestCase):
    """A stored credential."""

    def test_fields(self) -> None:
        """Never the key itself."""
        self.assert_fields(
            CredentialBody,
            [
                "id",
                "name",
                "provider",
                "base_url",
                "verify_tls",
                "api_key_last_four",
                "created_at",
                "updated_at",
            ],
            {},
        )

    def test_from_domain(self) -> None:
        """Every field of the credential."""
        stored = credential(base_url="https://llm.example.com", verify_tls=False)

        body = CredentialBody.from_domain(stored)

        self.assertEqual(body.model_dump(), vars(stored))


class SettingsBodyTest(SchemaTestCase):
    """The models of the steps."""

    def test_fields(self) -> None:
        """A default, and the steps."""
        self.assert_fields(
            StepSettingsBody,
            ["credential_id", "model"],
            {"context_window_tokens": None, "max_output_tokens": None},
        )
        self.assert_fields(
            SettingsBody, ["default"], {step.value: None for step in LlmStep}
        )

    def test_limits(self) -> None:
        """The model name and the token counts."""
        body = StepSettingsBody
        self.assert_accepts(body, _STEP, "model", "a" * 80)
        self.assert_refuses(body, _STEP, "model", "", "a" * 81, "a b", "ñ")
        for field in ("context_window_tokens", "max_output_tokens"):
            self.assert_accepts(body, _STEP, field, None, 1, 100_000_000)
            self.assert_refuses(body, _STEP, field, 0, 100_000_001, "5", 1.5, True)

    def test_room_for_input(self) -> None:
        """The answer must be smaller than the context."""
        for context, output in ((10, 10), (9, 10)):
            with self.subTest(context=context), self.assertRaises(ValueError):
                StepSettingsBody.model_validate_json(
                    f'{{"credential_id": "{uuid7()}", "model": "m",'
                    f' "context_window_tokens": {context},'
                    f' "max_output_tokens": {output}}}'
                )
        StepSettingsBody(
            credential_id=uuid7(),
            model="m",
            context_window_tokens=11,
            max_output_tokens=10,
        )

    def test_round_trip(self) -> None:
        """Every step and field survives both directions."""
        steps = [LlmStepSettings(uuid7(), f"m{n}", 20 + n, n + 1) for n in range(5)]
        for settings in (LlmSettings(*steps), LlmSettings(steps[0])):
            with self.subTest(settings=settings):
                body = SettingsBody.from_domain(settings)
                self.assertEqual(body.to_domain(), settings)


class KnownModelBodyTest(SchemaTestCase):
    """A suggestion from the catalogue."""

    def test_from_domain(self) -> None:
        """Every field, and sizes the catalogue does not say."""
        for context, output in ((128_000, 16_384), (None, None)):
            with self.subTest(context=context):
                body = KnownModelBody.from_domain(
                    KnownModel("gpt-4o-mini", True, context, output)
                )
                self.assertEqual(
                    body.model_dump(),
                    {
                        "id": "gpt-4o-mini",
                        "supports_vision": True,
                        "context_window_tokens": context,
                        "max_output_tokens": output,
                    },
                )
