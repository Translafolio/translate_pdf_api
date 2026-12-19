"""Accounts and sessions in PostgreSQL."""

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid7

from psycopg2.errors import UniqueViolation

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.user import LoginRecord, Session, User
from .database import Database


class PostgresUserStore:
    """Keep accounts, failed sign-ins and sessions."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def create_user(self, username: str, email: str, password_hash: str) -> User:
        """Create an account, or raise when the name or email is taken."""
        try:
            with self._database.transaction() as cursor:
                cursor.execute(
                    """
                    INSERT INTO api.users (id, username, email, password_hash)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, username, email, created_at
                    """,
                    (uuid7(), username, email, password_hash),
                )
                row = cursor.fetchone()
        except UniqueViolation as error:
            if error.diag.constraint_name == "uq_user_email":
                raise ApplicationError(
                    ProblemCode.EMAIL_TAKEN, "This email already has an account"
                ) from None
            raise ApplicationError(
                ProblemCode.USERNAME_TAKEN, "This username is taken"
            ) from None
        if row is None:
            raise RuntimeError("The database did not return the new user")
        return User(*row)

    def get_user(self, user_id: UUID) -> User:
        """Return an account."""
        with self._database.transaction() as cursor:
            cursor.execute(
                "SELECT id, username, email, created_at FROM api.users WHERE id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
        if row is None:
            raise not_found()
        return User(*row)

    def find_login(self, username: str) -> LoginRecord | None:
        """Return what is needed to check a sign-in."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT id, password_hash, locked_until
                FROM api.users WHERE username = %s
                """,
                (username,),
            )
            row = cursor.fetchone()
        return None if row is None else LoginRecord(*row)

    def record_failed_login(
        self, user_id: UUID, delay: Callable[[int], timedelta]
    ) -> None:
        """Count a failure and block sign-in for the delay it earns."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                UPDATE api.users SET failed_logins = failed_logins + 1
                WHERE id = %s RETURNING failed_logins
                """,
                (user_id,),
            )
            row = cursor.fetchone()
            if row is not None:
                cursor.execute(
                    """
                    UPDATE api.users SET locked_until = CURRENT_TIMESTAMP + %s
                    WHERE id = %s
                    """,
                    (delay(row[0]), user_id),
                )

    def create_session(self, session: Session) -> None:
        """Save a session and clear the account's failed sign-ins."""
        with self._database.transaction() as cursor:
            cursor.execute(
                "DELETE FROM api.sessions WHERE expires_at <= CURRENT_TIMESTAMP"
            )
            cursor.execute(
                """
                INSERT INTO api.sessions (token_sha256, user_id, expires_at)
                VALUES (%s, %s, %s)
                """,
                (session.token_sha256, session.user_id, session.expires_at),
            )
            cursor.execute(
                """
                UPDATE api.users SET failed_logins = 0, locked_until = NULL
                WHERE id = %s AND failed_logins > 0
                """,
                (session.user_id,),
            )

    def find_session(self, token_sha256: bytes) -> Session | None:
        """Return a session that has not expired."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT user_id, expires_at FROM api.sessions
                WHERE token_sha256 = %s AND expires_at > CURRENT_TIMESTAMP
                """,
                (token_sha256,),
            )
            row = cursor.fetchone()
        return None if row is None else Session(row[0], token_sha256, row[1])

    def delete_session(self, token_sha256: bytes) -> None:
        """Delete a session."""
        with self._database.transaction() as cursor:
            cursor.execute(
                "DELETE FROM api.sessions WHERE token_sha256 = %s", (token_sha256,)
            )
