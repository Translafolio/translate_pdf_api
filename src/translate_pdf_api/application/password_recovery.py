"""Email-based password recovery without exposing which accounts exist."""

import hashlib
import logging
import secrets
import smtplib
from datetime import timedelta

from ..domain.errors import ApplicationError, ProblemCode
from .ports import Clock, PasswordHasher, PasswordResetStore, ResetMailSender

logger = logging.getLogger(__name__)
RESET_LIFETIME = timedelta(hours=1)


class PasswordRecovery:
    """Issue single-use links and consume them to replace passwords."""

    def __init__(
        self,
        store: PasswordResetStore,
        passwords: PasswordHasher,
        sender: ResetMailSender,
        clock: Clock,
        web_origin: str,
    ) -> None:
        self._store = store
        self._passwords = passwords
        self._sender = sender
        self._clock = clock
        self._web_origin = web_origin

    def request(self, email: str, client_address: str) -> None:
        """Run after the HTTP response, keeping lookup and delivery off its path."""
        token = secrets.token_urlsafe(32)
        try:
            recipient = self._store.issue(
                email, client_address, _digest(token), self._clock() + RESET_LIFETIME
            )
            if recipient is not None:
                self._sender.send(
                    recipient, f"{self._web_origin}/reset-password#token={token}"
                )
        except (ApplicationError, OSError, smtplib.SMTPException, UnicodeError) as error:
            # Background work must never quote an address, token or SMTP response.
            logger.error("Password reset delivery failed: %s", type(error).__name__)

    def confirm(self, token: str, new_password: str) -> None:
        """Consume the link and end every session before accepting another use."""
        password_hash = self._passwords.hash(new_password)
        if not self._store.consume(_digest(token), password_hash):
            raise ApplicationError(
                ProblemCode.INVALID_RESET_LINK,
                "This reset link is invalid or has expired",
            )


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()
