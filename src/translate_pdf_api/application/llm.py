"""LLM credentials and settings."""

from dataclasses import replace
from uuid import UUID, uuid7

from ..domain.errors import ApplicationError, FieldError, ProblemCode, not_found
from ..domain.llm import (
    CredentialInput,
    EncryptedKey,
    KnownModel,
    LlmCredential,
    LlmProvider,
    LlmSettings,
)
from .ports import EndpointPolicy, KeyCipher, KeyUnreadable, LlmStore, ModelCatalog


class LlmConfiguration:
    """Manage a user's credentials, and the model of each step."""

    def __init__(
        self,
        store: LlmStore,
        cipher: KeyCipher,
        endpoints: EndpointPolicy,
        catalog: ModelCatalog,
    ) -> None:
        self._store = store
        self._cipher = cipher
        self._endpoints = endpoints
        self._catalog = catalog

    def known_models(self, provider: LlmProvider) -> list[KnownModel]:
        """Return the models known for a provider, to suggest as model names."""
        return list(self._catalog.models(provider))

    def list_credentials(self, user_id: UUID) -> list[LlmCredential]:
        """Return the user's credentials, by name."""
        return self._store.list_credentials(user_id)

    def test_connection(
        self, user_id: UUID, value: CredentialInput, credential_id: UUID | None
    ) -> list[str] | None:
        """Test without persisting the draft or sending stored keys to new endpoints."""
        self._check(value)
        if credential_id is not None and value.api_key is None:
            saved = self._store.load_credentials(user_id, {credential_id}).get(
                credential_id
            )
            if saved is None:
                raise not_found()
            if saved.credential.requires_new_key(value):
                raise _key_required("This change needs the API key again")
            if saved.key is not None:
                try:
                    key = self._cipher.decrypt(saved.key, user_id, credential_id)
                except KeyUnreadable:
                    raise _key_required("Enter the API key again") from None
                value = replace(value, api_key=key)
        if value.api_key is None and value.provider is not LlmProvider.OLLAMA:
            raise _key_required("This provider needs an API key")
        return self._endpoints.test_connection(value)

    def create_credential(self, user_id: UUID, value: CredentialInput) -> LlmCredential:
        """Store a credential with its key encrypted."""
        self._check(value)
        if value.api_key is None and value.provider is not LlmProvider.OLLAMA:
            raise _key_required("This provider needs an API key")
        credential_id = uuid7()
        key = self._encrypt(value, user_id, credential_id)
        return self._store.create_credential(user_id, credential_id, value, key)

    def replace_credential(
        self, user_id: UUID, credential_id: UUID, value: CredentialInput
    ) -> LlmCredential:
        """Replace a credential, keeping its key when none is given."""
        previous = self._store.get_credential(user_id, credential_id)
        self._check(value)
        key = self._encrypt(value, user_id, credential_id)
        while True:
            if value.api_key is None:
                if previous.requires_new_key(value):
                    raise _key_required("This change needs the API key again")
                if previous.api_key_last_four is None and (
                    value.provider is not LlmProvider.OLLAMA
                ):
                    raise _key_required("This provider needs an API key")
            replaced = self._store.replace_credential(user_id, previous, value, key)
            if replaced is not None:
                return replaced
            # The endpoint changed or the credential went away meanwhile: look again.
            previous = self._store.get_credential(user_id, credential_id)

    def delete_credential(self, user_id: UUID, credential_id: UUID) -> None:
        """Delete a credential that the settings don't use."""
        self._store.delete_credential(user_id, credential_id)

    def get_settings(self, user_id: UUID) -> LlmSettings:
        """Return the saved settings."""
        settings = self._store.get_settings(user_id)
        if settings is None:
            raise not_found()
        return settings

    def replace_settings(self, user_id: UUID, settings: LlmSettings) -> LlmSettings:
        """Save which model each step uses."""
        self._check_credentials(user_id, settings)
        self._store.replace_settings(user_id, settings)
        return settings

    def settings_for_run(
        self, user_id: UUID, requested: LlmSettings | None
    ) -> LlmSettings:
        """Return the requested settings, or the saved ones."""
        if requested is not None:
            self._check_credentials(user_id, requested)
            return requested
        saved = self._store.get_settings(user_id)
        if saved is None:
            raise ApplicationError(
                ProblemCode.LLM_SETTINGS_REQUIRED, "Choose an LLM model first"
            )
        return saved

    def _check(self, value: CredentialInput) -> None:
        value.check()
        if value.base_url is not None and not self._endpoints.allows(
            value.base_url, verify_tls=value.verify_tls, provider=value.provider
        ):
            raise ApplicationError(
                ProblemCode.ENDPOINT_NOT_ALLOWED,
                "The base URL is not allowed with these endpoint and TLS settings",
                errors=(FieldError("base_url", "Not an allowed address"),),
            )

    def _check_credentials(self, user_id: UUID, settings: LlmSettings) -> None:
        wanted = settings.credential_ids()
        if self._store.load_credentials(user_id, wanted).keys() != wanted:
            raise ApplicationError(
                ProblemCode.UNKNOWN_CREDENTIAL, "A credential does not exist"
            )

    def _encrypt(
        self, value: CredentialInput, user_id: UUID, credential_id: UUID
    ) -> EncryptedKey | None:
        if value.api_key is None:
            return None
        return self._cipher.encrypt(value.api_key, user_id, credential_id)


def _key_required(message: str) -> ApplicationError:
    return ApplicationError(
        ProblemCode.API_KEY_REQUIRED, message, errors=(FieldError("api_key", message),)
    )
