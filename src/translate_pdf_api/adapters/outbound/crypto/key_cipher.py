"""AES-256-GCM encryption of API keys."""

import os
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ....application.ports import KeyUnreadable
from ....domain.llm import EncryptedKey

_NONCE_BYTES = 12


class AesKeyCipher:
    """Encrypt keys so that each opens only for its own user and credential."""

    def __init__(self, encryption_key: bytes) -> None:
        self._aead = AESGCM(encryption_key)

    def encrypt(self, api_key: str, user_id: UUID, credential_id: UUID) -> EncryptedKey:
        """Encrypt a key with a fresh nonce."""
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = self._aead.encrypt(
            nonce, api_key.encode("utf-8"), _binding(user_id, credential_id)
        )
        return EncryptedKey(ciphertext, nonce, _last_four(api_key))

    def decrypt(self, key: EncryptedKey, user_id: UUID, credential_id: UUID) -> str:
        """Return the key, or raise KeyUnreadable."""
        try:
            plain = self._aead.decrypt(
                key.nonce, key.ciphertext, _binding(user_id, credential_id)
            )
        except InvalidTag:
            raise KeyUnreadable from None
        return plain.decode("utf-8")


def _binding(user_id: UUID, credential_id: UUID) -> bytes:
    """Stop a stored key from being moved to another user or credential."""
    return user_id.bytes + credential_id.bytes


def _last_four(api_key: str) -> str:
    """Return a hint for people, which reveals nothing of a very short key."""
    return api_key[-4:] if len(api_key) >= 12 else "…"
