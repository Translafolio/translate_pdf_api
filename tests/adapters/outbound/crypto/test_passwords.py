"""Argon2 password hashing."""

from unittest.mock import patch

from translate_pdf_api.adapters.outbound.crypto import passwords
from translate_pdf_api.adapters.outbound.crypto.passwords import Argon2PasswordHasher
from translate_pdf_api.application.ports import PasswordHasher
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode

from ....support.models import ModelTestCase


class Argon2PasswordHasherTest(ModelTestCase):
    """Hashes, checks and their limits."""

    def test_round_trip(self) -> None:
        """Salted Argon2id, which only its password matches."""
        hasher = Argon2PasswordHasher()

        first, second = hasher.hash("password"), hasher.hash("password")

        self.assertTrue(first.startswith("$argon2id$"))
        self.assertNotEqual(first, second)
        self.assertTrue(hasher.verify("password", first))
        self.assertFalse(hasher.verify("Password", first))

    def test_no_account(self) -> None:
        """Checked against a stand-in, and never a match."""
        hasher = Argon2PasswordHasher()

        self.assertFalse(hasher.verify("no account has this password", None))
        self.assertFalse(hasher.verify("other", None))

    def test_too_many_at_once(self) -> None:
        """Refused instead of queued without end."""
        with patch.object(passwords, "_MAX_WAITING", 1):
            hasher = Argon2PasswordHasher()
        with hasher._turn(), self.assertRaises(ApplicationError) as caught:
            hasher.hash("password")
        self.assertEqual(caught.exception.code, ProblemCode.UNAVAILABLE)
        self.assertTrue(hasher.hash("password"))

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(Argon2PasswordHasher, PasswordHasher)
