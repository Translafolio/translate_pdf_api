"""Accounts and sessions in PostgreSQL."""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid7

from psycopg2.errors import UniqueViolation
from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor

from ....domain.errors import ApplicationError, ProblemCode, not_found
from ....domain.user import LoginRecord, Session, User
from .content_lock import lock_all_contents
from .database import Database


class PostgresUserStore:
    """Keep accounts, failed sign-ins and sessions."""

    def __init__(
        self, database: Database, delete_cache: Callable[[Connection, UUID], None]
    ) -> None:
        self._database = database
        # Deletes what the SDK stored for a user, in the given transaction.
        self._delete_cache = delete_cache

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
                # Failures from before the account existed are not its own.
                _clear_failures(cursor, username)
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
                "SELECT id, password_hash FROM api.users WHERE username = %s",
                (username,),
            )
            row = cursor.fetchone()
        return None if row is None else LoginRecord(*row)

    def login_blocked_until(self, username: str) -> datetime | None:
        """Return until when sign-in is blocked for this name, if it is now."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                SELECT locked_until FROM api.login_failures
                WHERE username_sha256 = api.login_key(%s)
                    AND locked_until > CURRENT_TIMESTAMP
                """,
                (username,),
            )
            row = cursor.fetchone()
        return None if row is None else row[0]

    def record_login_attempt(
        self,
        username: str,
        *,
        failed: bool,
        delay: Callable[[int], timedelta],
        memory: timedelta,
    ) -> datetime | None:
        """Settle a checked password while holding the name's row."""
        if failed:
            with self._database.transaction() as cursor:
                cursor.execute(
                    """
                    DELETE FROM api.login_failures
                    WHERE failed_at < CURRENT_TIMESTAMP - %s
                    """,
                    (memory,),
                )
        with self._database.transaction() as cursor:
            if failed:
                # Makes sure there is a row to lock, also for the first failure.
                cursor.execute(
                    """
                    INSERT INTO api.login_failures (username_sha256)
                    VALUES (api.login_key(%s)) ON CONFLICT DO NOTHING
                    """,
                    (username,),
                )
            cursor.execute(
                """
                SELECT failures, locked_until, locked_until > CURRENT_TIMESTAMP
                FROM api.login_failures WHERE username_sha256 = api.login_key(%s)
                FOR UPDATE
                """,
                (username,),
            )
            row: tuple[int, datetime | None, bool | None] | None = cursor.fetchone()
            if row is None:
                return None
            failures, locked_until, blocked = row
            if blocked:
                return locked_until
            if failed:
                cursor.execute(
                    """
                    UPDATE api.login_failures SET
                        failures = failures + 1,
                        -- No block is stored for no delay: a request that waited for
                        -- this row began earlier, and would take it for one.
                        locked_until = CURRENT_TIMESTAMP + NULLIF(%s, INTERVAL '0'),
                        failed_at = CURRENT_TIMESTAMP
                    WHERE username_sha256 = api.login_key(%s)
                    """,
                    (delay(failures + 1), username),
                )
        return None

    def create_session(self, session: Session, password_hash: str) -> bool:
        """Save a session, unless the password was changed since it was checked."""
        with self._database.transaction() as cursor:
            cursor.execute(
                "DELETE FROM api.sessions WHERE expires_at <= CURRENT_TIMESTAMP"
            )
            # Waits for a change of the password, and keeps one from starting. It then
            # deletes this session with the others.
            cursor.execute(
                """
                SELECT username FROM api.users WHERE id = %s AND password_hash = %s
                FOR SHARE
                """,
                (session.user_id, password_hash),
            )
            row = cursor.fetchone()
            if row is None:
                return False
            cursor.execute(
                """
                INSERT INTO api.sessions (token_sha256, user_id, expires_at)
                VALUES (%s, %s, %s)
                """,
                (session.token_sha256, session.user_id, session.expires_at),
            )
            _clear_failures(cursor, row[0])
        return True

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

    def delete_sessions(self, user_id: UUID) -> None:
        """Delete all sessions of an account."""
        with self._database.transaction() as cursor:
            cursor.execute("DELETE FROM api.sessions WHERE user_id = %s", (user_id,))

    def change_password(self, session: Session, old_hash: str, new_hash: str) -> bool:
        """Replace a password, and delete every session of its account but this one."""
        with self._database.transaction() as cursor:
            cursor.execute(
                """
                UPDATE api.users SET password_hash = %s
                WHERE id = %s AND password_hash = %s
                """,
                (new_hash, session.user_id, old_hash),
            )
            if cursor.rowcount == 0:
                return False
            cursor.execute(
                "DELETE FROM api.sessions WHERE user_id = %s AND token_sha256 <> %s",
                (session.user_id, session.token_sha256),
            )
            cursor.execute(
                "DELETE FROM api.password_resets WHERE user_id = %s", (session.user_id,)
            )
        return True

    def delete_user(self, user_id: UUID) -> None:
        """Delete an account and all it owns, or raise while a run is active."""
        with (
            self._database.connection() as connection,
            connection.cursor() as cursor,
        ):
            # Runs and files are added under a lock on this row, so none can appear.
            cursor.execute(
                "SELECT 1 FROM api.users WHERE id = %s FOR UPDATE", (user_id,)
            )
            cursor.execute(
                """
                SELECT 1 FROM api.runs r JOIN api.files f ON f.id = r.file_id
                WHERE f.owner_id = %s AND r.status IN ('queued', 'running') LIMIT 1
                """,
                (user_id,),
            )
            if cursor.fetchone() is not None:
                raise ApplicationError(
                    ProblemCode.RUN_ACTIVE, "Cancel your active runs first"
                )
            cursor.execute("SELECT username FROM api.users WHERE id = %s", (user_id,))
            row = cursor.fetchone()
            if row is not None:
                _clear_failures(cursor, row[0])
            cursor.execute(
                "SELECT content_sha256 FROM api.files WHERE owner_id = %s", (user_id,)
            )
            contents = [row[0] for row in cursor.fetchall()]
            # Sessions, credentials, settings, files, runs and events go with it.
            cursor.execute("DELETE FROM api.users WHERE id = %s", (user_id,))
            self._delete_cache(connection, user_id)
            lock_all_contents(cursor)
            cursor.execute(
                """
                DELETE FROM api.file_contents c
                WHERE c.sha256 = ANY(%s::bytea[]) AND NOT EXISTS (
                    SELECT 1 FROM api.files f WHERE f.content_sha256 = c.sha256
                )
                """,
                (contents,),
            )


def _clear_failures(cursor: Cursor, username: str) -> None:
    cursor.execute(
        "DELETE FROM api.login_failures WHERE username_sha256 = api.login_key(%s)",
        (username,),
    )
