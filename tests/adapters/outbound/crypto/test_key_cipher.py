"""Encryption of API keys."""

from uuid import uuid7

from translate_pdf_api.adapters.outbound.crypto.key_cipher import AesKeyCipher
from translate_pdf_api.application.ports import KeyCipher, KeyUnreadable

from ....support.models import ModelTestCase


class AesKeyCipherTest(ModelTestCase):
    """A key opens only for its user and credential."""

    def setUp(self) -> None:
        """Encrypt one key."""
        self.cipher = AesKeyCipher(b"k" * 32)
        self.user_id, self.credential_id = uuid7(), uuid7()
        self.key = self.cipher.encrypt(
            "sk-0123456789ñ", self.user_id, self.credential_id
        )

    def test_round_trip(self) -> None:
        """With a fresh nonce each time."""
        again = self.cipher.encrypt(
            "sk-0123456789ñ", self.user_id, self.credential_id
        )

        self.assertEqual(
            self.cipher.decrypt(self.key, self.user_id, self.credential_id),
            "sk-0123456789ñ",
        )
        self.assertNotEqual(again.nonce, self.key.nonce)
        self.assertNotIn(b"sk-", self.key.ciphertext)
        self.assertEqual(len(self.key.nonce), 12)

    def test_bound_to_its_owner(self) -> None:
        """Another user, credential or encryption key can't read it."""
        cases = (
            (self.cipher, uuid7(), self.credential_id),
            (self.cipher, self.user_id, uuid7()),
            (AesKeyCipher(b"x" * 32), self.user_id, self.credential_id),
        )
        for cipher, user_id, credential_id in cases:
            with self.subTest(user=user_id), self.assertRaises(KeyUnreadable):
                cipher.decrypt(self.key, user_id, credential_id)

    def test_hint(self) -> None:
        """The last four characters, but nothing of a short key."""
        self.assertEqual(self.key.last_four, "789ñ")
        for api_key, hint in (("a" * 11, "…"), ("abcdefghijkl", "ijkl")):
            with self.subTest(api_key=api_key):
                key = self.cipher.encrypt(api_key, self.user_id, self.credential_id)
                self.assertEqual(key.last_four, hint)

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(AesKeyCipher, KeyCipher)
