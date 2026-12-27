"""Credentials and settings."""

import unittest
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.llm import LlmConfiguration
from translate_pdf_api.application.ports import (
    EndpointPolicy,
    KeyCipher,
    KeyUnreadable,
    LlmStore,
    ModelCatalog,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.llm import (
    CredentialInput,
    KnownModel,
    LlmProvider,
    StoredCredential,
)

from ..support.factories import credential, llm_settings

_URL = "https://llm.example.com"


def _input(
    provider: LlmProvider = LlmProvider.OPENAI,
    base_url: str | None = None,
    api_key: str | None = "key",
) -> CredentialInput:
    return CredentialInput("main", provider, base_url, True, api_key)


class LlmTestCase(unittest.TestCase):
    """Every endpoint is allowed."""

    def setUp(self) -> None:
        """Replace the store, the cipher and the policy."""
        self.store = Mock(spec=LlmStore)
        self.cipher = Mock(spec=KeyCipher)
        self.endpoints = Mock(spec=EndpointPolicy)
        self.endpoints.allows.return_value = True
        self.catalog = Mock(spec=ModelCatalog)
        self.llm = LlmConfiguration(
            self.store, self.cipher, self.endpoints, self.catalog
        )
        self.user_id = uuid7()

    def assert_refused(self, caught: ApplicationError, code: ProblemCode) -> None:
        """Check the code of a refusal."""
        self.assertEqual(caught.code, code)


class KnownModelsTest(LlmTestCase):
    """Suggestions for model names."""

    def test_known_models(self) -> None:
        """Those of the provider, in the catalogue's order."""
        models = (KnownModel("a", True, 1000, 100), KnownModel("b", False, None, None))
        self.catalog.models.return_value = models

        self.assertEqual(self.llm.known_models(LlmProvider.GROQ), list(models))
        self.catalog.models.assert_called_once_with(LlmProvider.GROQ)


class CredentialTest(LlmTestCase):
    """Creating, listing and deleting."""

    def test_list_and_delete(self) -> None:
        """Both are for the user only."""
        credential_id = uuid7()

        self.assertIs(
            self.llm.list_credentials(self.user_id),
            self.store.list_credentials.return_value,
        )
        self.llm.delete_credential(self.user_id, credential_id)

        self.store.list_credentials.assert_called_once_with(self.user_id)
        self.store.delete_credential.assert_called_once_with(
            self.user_id, credential_id
        )

    def test_create_encrypts_the_key(self) -> None:
        """The key is bound to the new ID."""
        value = _input()

        self.llm.create_credential(self.user_id, value)

        credential_id = self.store.create_credential.call_args.args[1]
        self.cipher.encrypt.assert_called_once_with("key", self.user_id, credential_id)
        self.store.create_credential.assert_called_once_with(
            self.user_id, credential_id, value, self.cipher.encrypt.return_value
        )

    def test_ollama_needs_no_key(self) -> None:
        """Nothing is encrypted."""
        url = "http://ollama.example.com:11434"
        value = CredentialInput("main", LlmProvider.OLLAMA, url, False, None)

        self.llm.create_credential(self.user_id, value)

        self.cipher.encrypt.assert_not_called()
        self.assertIsNone(self.store.create_credential.call_args.args[3])
        self.endpoints.allows.assert_called_once_with(url, verify_tls=False, provider=LlmProvider.OLLAMA)

    def test_key_required(self) -> None:
        """Every other provider needs one."""
        with self.assertRaises(ApplicationError) as caught:
            self.llm.create_credential(self.user_id, _input(api_key=None))

        self.assert_refused(caught.exception, ProblemCode.API_KEY_REQUIRED)
        self.store.create_credential.assert_not_called()

    def test_endpoint_not_allowed(self) -> None:
        """Nothing is stored for a forbidden address."""
        self.endpoints.allows.return_value = False

        with self.assertRaises(ApplicationError) as caught:
            self.llm.create_credential(self.user_id, _input(base_url=_URL))

        self.assert_refused(caught.exception, ProblemCode.ENDPOINT_NOT_ALLOWED)
        self.store.create_credential.assert_not_called()

    def test_invalid_combination(self) -> None:
        """The domain's rules apply."""
        with self.assertRaises(ApplicationError) as caught:
            self.llm.create_credential(self.user_id, _input(LlmProvider.OLLAMA))

        self.assert_refused(caught.exception, ProblemCode.INVALID_REQUEST)


class ConnectionTest(LlmTestCase):
    """Testing the draft does not store it or disclose another credential's key."""

    def test_new(self) -> None:
        self.endpoints.test_connection.return_value = []
        self.assertEqual(self.llm.test_connection(self.user_id, _input(), None), [])
        self.store.create_credential.assert_not_called()
        with self.assertRaises(ApplicationError):
            self.llm.test_connection(self.user_id, _input(api_key=None), None)
        self.endpoints.allows.return_value = False
        with self.assertRaises(ApplicationError):
            self.llm.test_connection(self.user_id, _input(base_url=_URL), None)
        self.endpoints.test_connection.assert_called_once_with(_input())

    def test_saved(self) -> None:
        saved = credential()
        draft = _input(api_key=None)
        self.store.load_credentials.return_value = {}
        with self.assertRaises(ApplicationError):
            self.llm.test_connection(self.user_id, draft, saved.id)
        self.store.load_credentials.return_value = {saved.id: StoredCredential(saved, Mock())}
        with self.assertRaises(ApplicationError):
            self.llm.test_connection(self.user_id, _input(base_url=_URL, api_key=None), saved.id)
        self.cipher.decrypt.assert_not_called()
        self.cipher.decrypt.return_value = "key"
        self.llm.test_connection(self.user_id, draft, saved.id)
        self.endpoints.test_connection.assert_called_once_with(_input())
        self.cipher.decrypt.side_effect = KeyUnreadable
        with self.assertRaises(ApplicationError):
            self.llm.test_connection(self.user_id, draft, saved.id)

    def test_keyless(self) -> None:
        saved = credential(provider=LlmProvider.OLLAMA, base_url=_URL, last_four=None)
        self.store.load_credentials.return_value = {saved.id: StoredCredential(saved, None)}
        draft = _input(LlmProvider.OLLAMA, _URL, None)
        self.llm.test_connection(self.user_id, draft, saved.id)
        self.endpoints.test_connection.assert_called_once_with(draft)


class ReplaceTest(LlmTestCase):
    """The stored key is only kept for the same endpoint."""

    def test_new_key(self) -> None:
        """It is encrypted and stored."""
        previous = credential()
        self.store.get_credential.return_value = previous
        value = _input(LlmProvider.ANTHROPIC)

        result = self.llm.replace_credential(self.user_id, previous.id, value)

        self.assertIs(result, self.store.replace_credential.return_value)
        self.store.replace_credential.assert_called_once_with(
            self.user_id, previous, value, self.cipher.encrypt.return_value
        )

    def test_kept_key(self) -> None:
        """A rename needs no key."""
        previous = credential()
        self.store.get_credential.return_value = previous
        value = _input(api_key=None)

        self.llm.replace_credential(self.user_id, previous.id, value)

        self.store.replace_credential.assert_called_once_with(
            self.user_id, previous, value, None
        )

    def test_key_needed_again(self) -> None:
        """A new endpoint, or a provider that needs a key where there was none."""
        cases = (
            (credential(), _input(LlmProvider.ANTHROPIC, api_key=None)),
            (
                credential(
                    provider=LlmProvider.OLLAMA, base_url=_URL, last_four=None
                ),
                _input(base_url=_URL, api_key=None),
            ),
        )
        for previous, value in cases:
            with self.subTest(value=value):
                self.store.get_credential.return_value = previous
                with self.assertRaises(ApplicationError) as caught:
                    self.llm.replace_credential(self.user_id, previous.id, value)
                self.assert_refused(caught.exception, ProblemCode.API_KEY_REQUIRED)
        self.store.replace_credential.assert_not_called()

    def test_ollama_without_a_key_stays_so(self) -> None:
        """No key is asked for."""
        previous = credential(
            provider=LlmProvider.OLLAMA, base_url=_URL, last_four=None
        )
        self.store.get_credential.return_value = previous

        self.llm.replace_credential(
            self.user_id, previous.id, _input(LlmProvider.OLLAMA, _URL, None)
        )

        self.store.replace_credential.assert_called_once()

    def test_changed_meanwhile(self) -> None:
        """The rules are applied again to what is stored now."""
        first = credential()
        second = credential(provider=LlmProvider.ANTHROPIC)
        self.store.get_credential.side_effect = [first, second]
        self.store.replace_credential.return_value = None

        with self.assertRaises(ApplicationError) as caught:
            self.llm.replace_credential(self.user_id, first.id, _input(api_key=None))

        self.assert_refused(caught.exception, ProblemCode.API_KEY_REQUIRED)
        self.store.replace_credential.assert_called_once()


class SettingsTest(LlmTestCase):
    """Which model each step uses."""

    def test_get(self) -> None:
        """Saved settings, or not found."""
        self.assertIs(
            self.llm.get_settings(self.user_id), self.store.get_settings.return_value
        )
        self.store.get_settings.return_value = None

        with self.assertRaises(ApplicationError) as caught:
            self.llm.get_settings(self.user_id)

        self.assert_refused(caught.exception, ProblemCode.NOT_FOUND)

    def test_replace(self) -> None:
        """All credentials must be the user's."""
        settings = llm_settings()
        self.store.load_credentials.return_value = dict.fromkeys(
            settings.credential_ids()
        )

        self.assertIs(self.llm.replace_settings(self.user_id, settings), settings)

        self.store.replace_settings.assert_called_once_with(self.user_id, settings)

    def test_unknown_credential(self) -> None:
        """Neither saved nor used for a run."""
        self.store.load_credentials.return_value = {}
        for call in (self.llm.replace_settings, self.llm.settings_for_run):
            with self.subTest(call=call.__name__):
                with self.assertRaises(ApplicationError) as caught:
                    call(self.user_id, llm_settings())
                self.assert_refused(caught.exception, ProblemCode.UNKNOWN_CREDENTIAL)
        self.store.replace_settings.assert_not_called()

    def test_settings_for_a_run(self) -> None:
        """The requested ones win over the saved ones."""
        requested = llm_settings()
        self.store.load_credentials.return_value = dict.fromkeys(
            requested.credential_ids()
        )

        self.assertIs(self.llm.settings_for_run(self.user_id, requested), requested)
        self.assertIs(
            self.llm.settings_for_run(self.user_id, None),
            self.store.get_settings.return_value,
        )

    def test_nothing_chosen(self) -> None:
        """A run needs a model."""
        self.store.get_settings.return_value = None

        with self.assertRaises(ApplicationError) as caught:
            self.llm.settings_for_run(self.user_id, None)

        self.assert_refused(caught.exception, ProblemCode.LLM_SETTINGS_REQUIRED)
