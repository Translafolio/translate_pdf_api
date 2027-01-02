"""Password recovery use case."""

import hashlib
import unittest
from unittest.mock import Mock

from translate_pdf_api.application.password_recovery import (
    RESET_LIFETIME,
    PasswordRecovery,
)
from translate_pdf_api.application.ports import (
    PasswordHasher,
    PasswordResetStore,
    ResetMailSender,
)
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode

from ..support.factories import NOW


class PasswordRecoveryTest(unittest.TestCase):
    """The use case never reveals a missing email or raw token to the store."""

    def setUp(self) -> None:
        self.store = Mock(spec=PasswordResetStore)
        self.passwords = Mock(spec=PasswordHasher)
        self.sender = Mock(spec=ResetMailSender)
        self.recovery = PasswordRecovery(
            self.store, self.passwords, self.sender, lambda: NOW, "https://web.example.test"
        )

    def test_issues_random_link_to_known_email(self) -> None:
        self.store.issue.return_value = "Known@Example.test"

        self.recovery.request("known@example.test", "127.0.0.1")
        self.recovery.request("known@example.test", "127.0.0.1")

        first_url = self.sender.send.call_args_list[0].args[1]
        second_url = self.sender.send.call_args_list[1].args[1]
        self.assertNotEqual(first_url, second_url)
        self.assertTrue(first_url.startswith("https://web.example.test/reset-password#token="))
        token = first_url.split("token=")[1]
        self.assertEqual(len(token), 43)
        self.assertEqual(
            self.store.issue.call_args_list[0].args,
            ("known@example.test", "127.0.0.1", hashlib.sha256(token.encode()).digest(), NOW + RESET_LIFETIME),
        )
        self.sender.send.assert_any_call("Known@Example.test", first_url)

    def test_unknown_or_limited_email_sends_nothing(self) -> None:
        self.store.issue.return_value = None

        self.recovery.request("unknown@example.test", "127.0.0.1")

        self.sender.send.assert_not_called()

    def test_delivery_failure_stays_private(self) -> None:
        self.store.issue.return_value = "known@example.test"
        self.sender.send.side_effect = OSError("private SMTP text")

        with self.assertLogs("translate_pdf_api.application.password_recovery") as logs:
            self.recovery.request("known@example.test", "127.0.0.1")

        self.assertNotIn("known@example.test", " ".join(logs.output))
        self.assertNotIn("private SMTP text", " ".join(logs.output))

    def test_store_failure_stays_private(self) -> None:
        self.store.issue.side_effect = ApplicationError(
            ProblemCode.UNAVAILABLE, "database text with an email"
        )

        with self.assertLogs("translate_pdf_api.application.password_recovery") as logs:
            self.recovery.request("known@example.test", "127.0.0.1")

        self.sender.send.assert_not_called()
        self.assertNotIn("known@example.test", " ".join(logs.output))
        self.assertNotIn("database text with an email", " ".join(logs.output))

    def test_confirm_consumes_hash_and_rejects_reuse(self) -> None:
        token = "a" * 43
        self.passwords.hash.return_value = "argon2-hash"
        self.store.consume.return_value = True

        self.recovery.confirm(token, "long new password")

        self.store.consume.assert_called_once_with(hashlib.sha256(token.encode()).digest(), "argon2-hash")
        self.passwords.hash.assert_called_once_with("long new password")

        self.store.consume.return_value = False
        with self.assertRaises(ApplicationError) as caught:
            self.recovery.confirm(token, "long new password")
        self.assertEqual(caught.exception.code, ProblemCode.INVALID_RESET_LINK)
