"""Routes for credentials and settings."""

from uuid import uuid7

from translate_pdf_api.domain.llm import CredentialInput, KnownModel, LlmProvider

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import credential, llm_settings

_INPUT = {"name": "main", "provider": "openai", "api_key": "key"}
_VALUE = CredentialInput("main", LlmProvider.OPENAI, None, True, "key")


class CredentialRoutesTest(ApiTestCase):
    """A user with one credential."""

    def setUp(self) -> None:
        """What the use case returns."""
        super().setUp()
        self.credential = credential()
        self.body = {
            "id": str(self.credential.id),
            "name": "main",
            "provider": "openai",
            "base_url": None,
            "verify_tls": True,
            "api_key_last_four": "1234",
            "created_at": "2026-01-02T03:04:05Z",
            "updated_at": "2026-01-02T03:04:05Z",
        }

    def test_list(self) -> None:
        """Without any key."""
        self.llm.list_credentials.return_value = [self.credential]

        response = self.client.get("/v1/llm-credentials", headers=AUTHORIZATION)

        self.assertEqual(response.json(), [self.body])
        self.llm.list_credentials.assert_called_once_with(self.session.user_id)

    def test_connection(self) -> None:
        """Test the draft as the signed-in user without storing a credential."""
        self.llm.test_connection.return_value = []
        response = self.client.post(
            "/v1/llm-credentials/test", json=_INPUT, headers=AUTHORIZATION
        )
        self.assertEqual(response.json(), {"connected": True, "models": []})
        self.llm.test_connection.assert_called_once_with(
            self.session.user_id, _VALUE, None
        )
        self.llm.create_credential.assert_not_called()

    def test_ollama_tags(self) -> None:
        body = {
            "name": "local",
            "provider": "ollama",
            "base_url": "https://example.com",
        }
        for models in (["llama:latest"], [], None):
            self.llm.test_connection.return_value = models
            response = self.client.post(
                "/v1/llm-credentials/test", json=body, headers=AUTHORIZATION
            )
            self.assertEqual(
                response.json(),
                {"connected": models is not None, "models": models or []},
            )

    def test_create(self) -> None:
        """The key goes in, and only its hint comes back."""
        self.llm.create_credential.return_value = self.credential

        response = self.client.post(
            "/v1/llm-credentials", json=_INPUT, headers=AUTHORIZATION
        )

        self.assertEqual((response.status_code, response.json()), (201, self.body))
        self.llm.create_credential.assert_called_once_with(self.session.user_id, _VALUE)

    def test_replace(self) -> None:
        """For the ID of the path."""
        self.llm.replace_credential.return_value = self.credential

        response = self.client.put(
            f"/v1/llm-credentials/{self.credential.id}",
            json=_INPUT,
            headers=AUTHORIZATION,
        )

        self.assertEqual((response.status_code, response.json()), (200, self.body))
        self.llm.replace_credential.assert_called_once_with(
            self.session.user_id, self.credential.id, _VALUE
        )

    def test_delete(self) -> None:
        """Nothing comes back."""
        credential_id = uuid7()

        response = self.client.delete(
            f"/v1/llm-credentials/{credential_id}", headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 204)
        self.llm.delete_credential.assert_called_once_with(
            self.session.user_id, credential_id
        )


class SettingsRoutesTest(ApiTestCase):
    """The models of the steps."""

    def setUp(self) -> None:
        """One model for every step."""
        super().setUp()
        self.settings = llm_settings()
        step = {
            "credential_id": str(self.settings.default.credential_id),
            "model": "model",
            "context_window_tokens": None,
            "max_output_tokens": None,
        }
        self.body = {
            "default": step,
            "ocr": None,
            "translation": None,
            "layout": None,
            "font_selection": None,
        }

    def test_get(self) -> None:
        """The saved settings."""
        self.llm.get_settings.return_value = self.settings

        response = self.client.get("/v1/llm-settings", headers=AUTHORIZATION)

        self.assertEqual(response.json(), self.body)
        self.llm.get_settings.assert_called_once_with(self.session.user_id)

    def test_replace(self) -> None:
        """The settings of the body."""
        self.llm.replace_settings.return_value = self.settings

        response = self.client.put(
            "/v1/llm-settings", json=self.body, headers=AUTHORIZATION
        )

        self.assertEqual((response.status_code, response.json()), (200, self.body))
        self.llm.replace_settings.assert_called_once_with(
            self.session.user_id, self.settings
        )


class ModelRoutesTest(ApiTestCase):
    """The models known for a provider."""

    def test_list(self) -> None:
        """In the order of the use case, for the provider that was asked for."""
        self.llm.known_models.return_value = [
            KnownModel("b", True, 128_000, 16_384),
            KnownModel("a", False, None, None),
        ]

        response = self.client.get(
            "/v1/llm-models?provider=openai", headers=AUTHORIZATION
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "id": "b",
                    "supports_vision": True,
                    "context_window_tokens": 128_000,
                    "max_output_tokens": 16_384,
                },
                {
                    "id": "a",
                    "supports_vision": False,
                    "context_window_tokens": None,
                    "max_output_tokens": None,
                },
            ],
        )
        self.llm.known_models.assert_called_once_with(LlmProvider.OPENAI)

    def test_nothing_known(self) -> None:
        """An empty list, not an error."""
        self.llm.known_models.return_value = []

        response = self.client.get(
            "/v1/llm-models?provider=ollama", headers=AUTHORIZATION
        )

        self.assertEqual((response.status_code, response.json()), (200, []))

    def test_wrong_provider(self) -> None:
        """One that is missing or that the API does not know."""
        for query in ("", "?provider=", "?provider=unknown", "?provider=OpenAI"):
            with self.subTest(query=query):
                body = self.assert_problem(
                    self.client.get(f"/v1/llm-models{query}", headers=AUTHORIZATION),
                    422,
                    "invalid_request",
                )
                errors = body["errors"]
                if not isinstance(errors, list):
                    self.fail("The errors are not a list")
                self.assertEqual([error["field"] for error in errors], ["provider"])
        self.llm.known_models.assert_not_called()

    def test_signed_out(self) -> None:
        """The token is checked before the provider."""
        self.assert_problem(
            self.client.get("/v1/llm-models?provider=unknown"), 401, "unauthenticated"
        )
