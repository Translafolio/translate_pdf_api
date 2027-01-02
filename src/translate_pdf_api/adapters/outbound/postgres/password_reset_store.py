"""Atomic reset-link issuance, throttling and consumption in PostgreSQL."""

import hashlib
from datetime import datetime

from .database import Database


class PostgresPasswordResetStore:
    """Keep only hashes of reset tokens and throttle known and unknown emails."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def issue(
        self, email: str, client_address: str, token_sha256: bytes, expires_at: datetime
    ) -> str | None:
        """Issue at most one token per email per 15 minutes and ten per IP per hour."""
        email_key = _key("email", email.casefold())
        address_key = _key("address", client_address)
        with self._database.transaction() as cursor:
            cursor.execute(
                "DELETE FROM api.password_reset_limits WHERE window_started_at < CURRENT_TIMESTAMP - INTERVAL '1 hour'"
            )
            cursor.execute(
                """
                INSERT INTO api.password_reset_limits (key_sha256) VALUES (%s)
                ON CONFLICT (key_sha256) DO UPDATE SET
                    window_started_at = CASE
                        WHEN api.password_reset_limits.window_started_at < CURRENT_TIMESTAMP - INTERVAL '1 hour'
                        THEN CURRENT_TIMESTAMP ELSE api.password_reset_limits.window_started_at END,
                    attempts = CASE
                        WHEN api.password_reset_limits.window_started_at < CURRENT_TIMESTAMP - INTERVAL '1 hour'
                        THEN 1 ELSE LEAST(api.password_reset_limits.attempts + 1, 11) END
                RETURNING attempts
                """,
                (address_key,),
            )
            address_row = cursor.fetchone()
            if address_row is None:
                raise RuntimeError("The database did not return the address limit")
            address_attempts: int = address_row[0]
            if address_attempts > 10:
                return None
            cursor.execute(
                """
                INSERT INTO api.password_reset_limits (key_sha256) VALUES (%s)
                ON CONFLICT (key_sha256) DO UPDATE SET
                    window_started_at = CASE
                        WHEN api.password_reset_limits.window_started_at < CURRENT_TIMESTAMP - INTERVAL '15 minutes'
                        THEN CURRENT_TIMESTAMP ELSE api.password_reset_limits.window_started_at END,
                    attempts = CASE
                        WHEN api.password_reset_limits.window_started_at < CURRENT_TIMESTAMP - INTERVAL '15 minutes'
                        THEN 1 ELSE LEAST(api.password_reset_limits.attempts + 1, 11) END
                RETURNING attempts
                """,
                (email_key,),
            )
            email_row = cursor.fetchone()
            if email_row is None:
                raise RuntimeError("The database did not return the email limit")
            email_attempts: int = email_row[0]
            if email_attempts > 1:
                return None
            cursor.execute(
                "SELECT id, email::text FROM api.users WHERE email = %s",
                (email,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            user_id, recipient = row
            cursor.execute(
                """
                INSERT INTO api.password_resets (user_id, token_sha256, expires_at)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    token_sha256 = EXCLUDED.token_sha256,
                    created_at = CURRENT_TIMESTAMP,
                    expires_at = EXCLUDED.expires_at
                """,
                (user_id, token_sha256, expires_at),
            )
            return str(recipient)

    def consume(self, token_sha256: bytes, password_hash: str) -> bool:
        """Consume once, replace password, revoke sessions and other links."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                DELETE FROM api.password_resets
                WHERE token_sha256 = %s AND expires_at > CURRENT_TIMESTAMP
                RETURNING user_id
                """,
                (token_sha256,),
            )
            row = cursor.fetchone()
            if row is None:
                return False
            user_id = row[0]
            cursor.execute(
                "UPDATE api.users SET password_hash = %s WHERE id = %s",
                (password_hash, user_id),
            )
            cursor.execute("DELETE FROM api.sessions WHERE user_id = %s", (user_id,))
            cursor.execute("DELETE FROM api.password_resets WHERE user_id = %s", (user_id,))
            return True


def _key(kind: str, value: str) -> bytes:
    return hashlib.sha256(f"{kind}:{value}".encode()).digest()
