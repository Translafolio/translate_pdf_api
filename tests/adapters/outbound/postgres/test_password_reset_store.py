"""Password reset storage and throttling in PostgreSQL."""

import unittest
from datetime import UTC, datetime, timedelta

from translate_pdf_api.adapters.outbound.postgres.password_reset_store import (
    PostgresPasswordResetStore,
)

from ....support.database import DatabaseTestCase, fake_database


class PasswordResetStoreTest(DatabaseTestCase):
    """Reset links and rate limits survive concurrent API processes."""

    def setUp(self) -> None:
        super().setUp()
        self.store = PostgresPasswordResetStore(self.database)
        self.user = self.new_user()

    def issue(self, token: bytes, email: str | None = None, address: str = "192.0.2.1") -> str | None:
        return self.store.issue(email or self.user.email, address, token, datetime.now(UTC) + timedelta(minutes=59))

    def test_known_email_and_atomic_single_use(self) -> None:
        token = b"a" * 32
        self.assertEqual(self.issue(token), self.user.email)
        self.assertFalse(self.store.consume(b"x" * 32, "replacement"))
        with self.admin() as cursor:
            cursor.execute(
                "INSERT INTO api.sessions (token_sha256, user_id, expires_at) VALUES (%s, %s, CURRENT_TIMESTAMP + INTERVAL '1 day')",
                (b"s" * 32, self.user.id),
            )
        self.assertTrue(self.store.consume(token, "replacement"))
        self.assertFalse(self.store.consume(token, "again"))
        self.assertEqual(self.value("SELECT password_hash FROM api.users"), "replacement")
        self.assertEqual(self.count("sessions"), 0)
        self.assertEqual(self.count("password_resets"), 0)

    def test_unknown_and_case_insensitive_limit(self) -> None:
        self.assertIsNone(self.issue(b"a" * 32, "missing@example.com"))
        self.assertIsNone(self.issue(b"b" * 32, "MISSING@example.com"))
        self.assertEqual(self.count("password_resets"), 0)
        self.assertEqual(self.issue(b"c" * 32, self.user.email.upper()), self.user.email)
        self.assertIsNone(self.issue(b"d" * 32))
        self.assertEqual(
            bytes(self.value("SELECT token_sha256 FROM api.password_resets")),
            b"c" * 32,
        )

    def test_email_limit_renews_and_replaces_old_link(self) -> None:
        self.issue(b"a" * 32)
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.password_reset_limits SET window_started_at = CURRENT_TIMESTAMP - INTERVAL '16 minutes'"
            )
        self.assertEqual(self.issue(b"b" * 32), self.user.email)
        self.assertFalse(self.store.consume(b"a" * 32, "old"))
        self.assertTrue(self.store.consume(b"b" * 32, "new"))

    def test_address_limit_includes_unknown_emails(self) -> None:
        for number in range(10):
            self.assertIsNone(self.issue(bytes([number]) * 32, f"unknown{number}@example.com"))
        self.assertIsNone(self.issue(b"z" * 32))
        self.assertEqual(self.count("password_resets"), 0)

    def test_address_limit_does_not_consume_email_limit(self) -> None:
        for number in range(10):
            self.issue(bytes([number]) * 32, f"unknown{number}@example.com")
        self.assertIsNone(self.issue(b"z" * 32, self.user.email))

        self.assertEqual(
            self.issue(b"y" * 32, self.user.email, "192.0.2.2"), self.user.email
        )

    def test_expired_link_fails(self) -> None:
        self.issue(b"a" * 32)
        with self.admin() as cursor:
            cursor.execute(
                "UPDATE api.password_resets SET created_at = CURRENT_TIMESTAMP - INTERVAL '2 hours', expires_at = CURRENT_TIMESTAMP - INTERVAL '1 hour'"
            )
        self.assertFalse(self.store.consume(b"a" * 32, "new"))
        self.assertEqual(self.value("SELECT password_hash FROM api.users"), "unused")


class PasswordResetStoreMissingRowsTest(unittest.TestCase):
    """The store fails closed if a limit query returns no row."""

    def test_missing_address_limit(self) -> None:
        store = PostgresPasswordResetStore(fake_database(None))

        with self.assertRaisesRegex(
            RuntimeError, "The database did not return the address limit"
        ):
            store.issue(
                "person@example.test",
                "192.0.2.1",
                b"x" * 32,
                datetime.now(UTC) + timedelta(minutes=59),
            )

    def test_missing_email_limit(self) -> None:
        store = PostgresPasswordResetStore(fake_database((1,), None))

        with self.assertRaisesRegex(
            RuntimeError, "The database did not return the email limit"
        ):
            store.issue(
                "person@example.test",
                "192.0.2.1",
                b"x" * 32,
                datetime.now(UTC) + timedelta(minutes=59),
            )
