"""LLM credentials and settings in PostgreSQL."""

from collections.abc import Collection
from datetime import datetime
from uuid import UUID

from psycopg2.errors import ForeignKeyViolation, UniqueViolation

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.llm import (
    CredentialInput,
    EncryptedKey,
    LlmCredential,
    LlmProvider,
    LlmSettings,
    LlmStepSettings,
    StoredCredential,
)
from .database import Database

_DEFAULT_STEP = "default"

type _CredentialRow = tuple[
    UUID, str, str, str | None, bool, str | None, datetime, datetime
]


class PostgresLlmStore:
    """Keep each user's credentials, with encrypted keys, and settings."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def list_credentials(self, user_id: UUID) -> list[LlmCredential]:
        """Return the user's credentials, by name."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT id, name, provider, base_url, verify_tls, api_key_last_four,
                       created_at, updated_at
                FROM api.llm_credentials WHERE user_id = %s ORDER BY name
                """,
                (user_id,),
            )
            return [_credential(row) for row in cursor.fetchall()]

    def get_credential(self, user_id: UUID, credential_id: UUID) -> LlmCredential:
        """Return one of the user's credentials."""
        found = self.load_credentials(user_id, [credential_id])
        if credential_id not in found:
            raise not_found()
        return found[credential_id].credential

    def create_credential(
        self,
        user_id: UUID,
        credential_id: UUID,
        value: CredentialInput,
        key: EncryptedKey | None,
    ) -> LlmCredential:
        """Save a new credential."""
        created = self._write(
            """
            INSERT INTO api.llm_credentials (
                name, provider, base_url, verify_tls,
                api_key_ciphertext, api_key_nonce, api_key_last_four, user_id, id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, name, provider, base_url, verify_tls, api_key_last_four,
                      created_at, updated_at
            """,
            (*_values(value), *_key_values(key), user_id, credential_id),
        )
        if created is None:
            raise RuntimeError("The database did not return the new credential")
        return created

    def replace_credential(
        self,
        user_id: UUID,
        previous: LlmCredential,
        value: CredentialInput,
        key: EncryptedKey | None,
    ) -> LlmCredential | None:
        """Replace a credential. The stored key stays when no key is given.

        Return None, and change nothing, when the credential's endpoint is no longer
        the one the caller saw. Otherwise a kept key could end up with an endpoint that
        it was never meant for. Other changes made meanwhile don't matter.
        """
        return self._write(
            """
            UPDATE api.llm_credentials SET
                name = %s, provider = %s, base_url = %s, verify_tls = %s,
                api_key_ciphertext = COALESCE(%s, api_key_ciphertext),
                api_key_nonce = COALESCE(%s, api_key_nonce),
                api_key_last_four = COALESCE(%s, api_key_last_four)
            WHERE user_id = %s AND id = %s AND (
                %s OR (
                    provider = %s AND base_url IS NOT DISTINCT FROM %s
                    AND verify_tls = %s
                )
            )
            RETURNING id, name, provider, base_url, verify_tls, api_key_last_four,
                      created_at, updated_at
            """,
            (
                *_values(value),
                *_key_values(key),
                user_id,
                previous.id,
                # A new key arrives together with its endpoint.
                key is not None,
                previous.provider.value,
                previous.base_url,
                previous.verify_tls,
            ),
        )

    def delete_credential(self, user_id: UUID, credential_id: UUID) -> None:
        """Delete a credential that the settings don't use."""
        try:
            with self._database.transaction() as cursor:
                cursor.execute(
                    "DELETE FROM api.llm_credentials WHERE user_id = %s AND id = %s",
                    (user_id, credential_id),
                )
                deleted = cursor.rowcount == 1
        except ForeignKeyViolation:
            raise ApplicationError(
                ProblemCode.CREDENTIAL_IN_USE, "Your LLM settings use this credential"
            ) from None
        if not deleted:
            raise not_found()

    def load_credentials(
        self, user_id: UUID, credential_ids: Collection[UUID]
    ) -> dict[UUID, StoredCredential]:
        """Return those of the credentials that exist and belong to the user."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT id, name, provider, base_url, verify_tls, api_key_last_four,
                       created_at, updated_at, api_key_ciphertext, api_key_nonce
                FROM api.llm_credentials WHERE user_id = %s AND id = ANY(%s)
                """,
                (user_id, list(credential_ids)),
            )
            return {
                row[0]: StoredCredential(
                    _credential(row[:8]),
                    None
                    if row[8] is None
                    else EncryptedKey(bytes(row[8]), bytes(row[9]), row[5]),
                )
                for row in cursor.fetchall()
            }

    def get_settings(self, user_id: UUID) -> LlmSettings | None:
        """Return the saved settings, if there are any."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT step, credential_id, model, context_window_tokens,
                       max_output_tokens
                FROM api.llm_settings WHERE user_id = %s
                """,
                (user_id,),
            )
            steps = {row[0]: LlmStepSettings(*row[1:]) for row in cursor.fetchall()}
        if _DEFAULT_STEP not in steps:
            return None
        return LlmSettings(**steps)

    def replace_settings(self, user_id: UUID, settings: LlmSettings) -> None:
        """Replace the saved settings."""
        rows = {_DEFAULT_STEP: settings.default} | {
            step.value: value for step, value in settings.overrides().items()
        }
        try:
            with self._database.transaction() as cursor:
                # Two replacements at once must not mix their steps.
                cursor.execute(
                    "SELECT 1 FROM api.users WHERE id = %s FOR UPDATE", (user_id,)
                )
                cursor.execute(
                    "DELETE FROM api.llm_settings WHERE user_id = %s", (user_id,)
                )
                for step, value in rows.items():
                    cursor.execute(
                        """
                        INSERT INTO api.llm_settings (
                            user_id, step, credential_id, model,
                            context_window_tokens, max_output_tokens
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            user_id,
                            step,
                            value.credential_id,
                            value.model,
                            value.context_window_tokens,
                            value.max_output_tokens,
                        ),
                    )
        except ForeignKeyViolation:
            # Deleted since it was checked.
            raise ApplicationError(
                ProblemCode.UNKNOWN_CREDENTIAL, "A credential does not exist"
            ) from None

    def _write(
        self, query: str, values: tuple[object, ...]
    ) -> LlmCredential | None:
        try:
            with self._database.transaction() as cursor:
                cursor.execute(query, values)
                row = cursor.fetchone()
        except UniqueViolation:
            raise ApplicationError(
                ProblemCode.CREDENTIAL_NAME_TAKEN,
                "You already have a credential with this name",
            ) from None
        return None if row is None else _credential(row)


def _credential(row: _CredentialRow) -> LlmCredential:
    return LlmCredential(
        id=row[0],
        name=row[1],
        provider=LlmProvider(row[2]),
        base_url=row[3],
        verify_tls=row[4],
        api_key_last_four=row[5],
        created_at=row[6],
        updated_at=row[7],
    )


def _values(value: CredentialInput) -> tuple[object, ...]:
    return (value.name, value.provider.value, value.base_url, value.verify_tls)


def _key_values(key: EncryptedKey | None) -> tuple[object, ...]:
    if key is None:
        return (None, None, None)
    return (key.ciphertext, key.nonce, key.last_four)
