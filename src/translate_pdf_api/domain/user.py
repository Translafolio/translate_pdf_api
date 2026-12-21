"""Accounts, sign-in and sessions."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

SESSION_LIFETIME = timedelta(days=7)
# A session of a sign-in that asked to be remembered.
REMEMBERED_SESSION_LIFETIME = timedelta(days=90)
FREE_LOGIN_ATTEMPTS = 5
MAX_LOGIN_DELAY = timedelta(minutes=15)
# Failed sign-ins of a name are forgotten this long after the last one.
LOGIN_FAILURE_MEMORY = timedelta(days=1)


@dataclass(frozen=True)
class User:
    """An account."""

    id: UUID
    username: str
    email: str
    created_at: datetime


@dataclass(frozen=True)
class LoginRecord:
    """What is needed to check a sign-in."""

    user_id: UUID
    password_hash: str


@dataclass(frozen=True)
class Session:
    """A signed-in user. The token itself is never kept, only its hash."""

    user_id: UUID
    token_sha256: bytes
    expires_at: datetime


def login_delay(failed_logins: int) -> timedelta:
    """Return how long to block sign-in after this many failures in a row."""
    if failed_logins < FREE_LOGIN_ATTEMPTS:
        return timedelta()
    seconds = 2 ** min(failed_logins - FREE_LOGIN_ATTEMPTS, 10)
    return min(timedelta(seconds=seconds), MAX_LOGIN_DELAY)
