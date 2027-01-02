"""Send password recovery links through authenticated TLS SMTP."""

import smtplib
import ssl
from email.message import EmailMessage


class SmtpResetMailSender:
    """Deliver a short, plain-text recovery message."""

    def __init__(
        self, host: str, port: int, username: str, password: str, sender: str
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._sender = sender

    def send(self, email: str, url: str) -> None:
        """Submit one message over TLS without exposing the URL in logs."""
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = email
        message["Subject"] = "Reset your Translate PDF password"
        message.set_content(
            "Use this link to reset your password. It expires in one hour and can only be used once.\n\n"
            f"{url}\n\nIf you did not ask for this, you can ignore this message."
        )
        with smtplib.SMTP_SSL(
            self._host,
            self._port,
            timeout=10,
            context=ssl.create_default_context(),
        ) as smtp:
            smtp.login(self._username, self._password)
            smtp.send_message(message)
