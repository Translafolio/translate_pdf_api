"""Accounts and sessions."""

import hashlib
import math
import secrets
from datetime import datetime
from uuid import UUID

from ..domain.errors import ApplicationError, ProblemCode
from ..domain.user import (
    LOGIN_FAILURE_MEMORY,
    REMEMBERED_SESSION_LIFETIME,
    SESSION_LIFETIME,
    LoginRecord,
    Session,
    User,
    login_delay,
)
from .ports import Clock, PasswordHasher, UserStore


class Accounts:
    """Sign up, sign in, sign out and delete accounts."""

    def __init__(
        self,
        users: UserStore,
        passwords: PasswordHasher,
        clock: Clock,
        *,
        signup_enabled: bool,
    ) -> None:
        self._users = users
        self._passwords = passwords
        self._clock = clock
        self._signup_enabled = signup_enabled

    def sign_up(self, username: str, email: str, password: str) -> User:
        """Create an account."""
        if not self._signup_enabled:
            raise ApplicationError(
                ProblemCode.SIGNUP_DISABLED, "This server does not accept new accounts"
            )
        return self._users.create_user(username, email, self._passwords.hash(password))

    def sign_in(
        self, username: str, password: str, *, remember_me: bool = False
    ) -> tuple[str, Session]:
        """Return a new token and its session, which lasts longer when remembered."""
        login = self._check_login(username, password)
        token = secrets.token_urlsafe(32)
        lifetime = REMEMBERED_SESSION_LIFETIME if remember_me else SESSION_LIFETIME
        expires_at = self._clock() + lifetime
        session = Session(login.user_id, _hash_token(token), expires_at)
        self._users.create_session(session)
        return token, session

    def authenticate(self, token: str) -> Session:
        """Return the session of a token, or raise when it isn't valid."""
        session = self._users.find_session(_hash_token(token))
        if session is None:
            raise unauthenticated()
        return session

    def is_active(self, session: Session) -> bool:
        """Tell whether a session still works."""
        return self._users.find_session(session.token_sha256) is not None

    def sign_out(self, session: Session) -> None:
        """Make the session's token useless."""
        self._users.delete_session(session.token_sha256)

    def get_user(self, user_id: UUID) -> User:
        """Return the account."""
        return self._users.get_user(user_id)

    def delete(self, user_id: UUID, password: str) -> None:
        """Delete an account and all it owns.

        The password is needed again, as a stolen token must not be enough for this.
        """
        self._check_login(self._users.get_user(user_id).username, password)
        self._users.delete_user(user_id)

    def _check_login(self, username: str, password: str) -> LoginRecord:
        """Return the account, or count a failure and raise.

        A name without an account is treated the same, so it can't be told apart.
        """
        # Spares the slow check of a password while sign-in is blocked anyway.
        self._refuse_while_blocked(self._users.login_blocked_until(username))
        login = self._users.find_login(username)
        matches = self._passwords.verify(
            password, None if login is None else login.password_hash
        )
        # Passwords sent at once have all passed the first check, so the outcome
        # counts only if no block has started while this one was checked.
        self._refuse_while_blocked(
            self._users.record_login_attempt(
                username,
                failed=login is None or not matches,
                delay=login_delay,
                memory=LOGIN_FAILURE_MEMORY,
            )
        )
        if login is None or not matches:
            raise ApplicationError(
                ProblemCode.INVALID_LOGIN, "The username or password is wrong"
            )
        return login

    def _refuse_while_blocked(self, blocked_until: datetime | None) -> None:
        if blocked_until is None:
            return
        remaining = (blocked_until - self._clock()).total_seconds()
        raise ApplicationError(
            ProblemCode.TOO_MANY_ATTEMPTS,
            "Too many failed attempts; try again later",
            retry_after_seconds=max(1, math.ceil(remaining)),
        )


def unauthenticated() -> ApplicationError:
    """Build the answer to a missing, wrong or expired token."""
    return ApplicationError(ProblemCode.UNAUTHENTICATED, "Sign in first")


def _hash_token(token: str) -> bytes:
    # The token is random, so a fast hash is enough.
    return hashlib.sha256(token.encode("utf-8")).digest()
