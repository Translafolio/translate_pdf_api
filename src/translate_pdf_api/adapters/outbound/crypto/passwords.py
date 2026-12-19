"""Argon2id password hashing."""

from collections.abc import Iterator
from contextlib import contextmanager
from threading import BoundedSemaphore

import argon2

from ....domain.errors import ApplicationError, ProblemCode

# Each hash uses 64 MiB, so many sign-ins at once must not exhaust the memory.
_MAX_CONCURRENT_HASHES = 4
# More than this many at a time are refused, so they can't use up every API thread.
_MAX_WAITING = 16


class Argon2PasswordHasher:
    """Hash and check passwords with the library's recommended settings."""

    def __init__(self) -> None:
        self._hasher = argon2.PasswordHasher()
        self._slots = BoundedSemaphore(_MAX_CONCURRENT_HASHES)
        self._waiting = BoundedSemaphore(_MAX_WAITING)
        self._no_account_hash = self._hasher.hash("no account has this password")

    def hash(self, password: str) -> str:
        """Return a salted hash that includes its settings."""
        with self._turn():
            return self._hasher.hash(password)

    def verify(self, password: str, password_hash: str | None) -> bool:
        """Check a password, taking as long when there is no account."""
        with self._turn():
            try:
                self._hasher.verify(password_hash or self._no_account_hash, password)
            except argon2.exceptions.VerificationError:
                return False
        return password_hash is not None

    @contextmanager
    def _turn(self) -> Iterator[None]:
        if not self._waiting.acquire(blocking=False):
            raise ApplicationError(
                ProblemCode.UNAVAILABLE, "Too many sign-ins at once; try again"
            )
        try:
            with self._slots:
                yield
        finally:
            self._waiting.release()
