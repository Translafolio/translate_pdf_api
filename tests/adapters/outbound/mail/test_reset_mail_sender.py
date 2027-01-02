"""Password reset mail uses authenticated, certificate-checked SMTP."""

import ssl
import unittest
from unittest.mock import Mock, patch

from translate_pdf_api.adapters.outbound.mail.reset_mail_sender import (
    SmtpResetMailSender,
)


class SmtpResetMailSenderTest(unittest.TestCase):
    """The message goes only to SMTP, and its certificate is verified."""

    @patch(
        "translate_pdf_api.adapters.outbound.mail.reset_mail_sender.smtplib.SMTP_SSL"
    )
    def test_send(self, smtp_ssl: Mock) -> None:
        sender = SmtpResetMailSender(
            "smtp.example.test", 465, "mailer", "secret", "from@example.test"
        )
        url = "https://web.example.test/reset-password#token=secret-token"

        sender.send("to@example.test", url)

        smtp_ssl.assert_called_once()
        self.assertEqual(smtp_ssl.call_args.args, ("smtp.example.test", 465))
        self.assertEqual(smtp_ssl.call_args.kwargs["timeout"], 10)
        context = smtp_ssl.call_args.kwargs["context"]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        smtp = smtp_ssl.return_value.__enter__.return_value
        smtp.login.assert_called_once_with("mailer", "secret")
        message = smtp.send_message.call_args.args[0]
        self.assertEqual(message["From"], "from@example.test")
        self.assertEqual(message["To"], "to@example.test")
        self.assertIn(url, message.get_content())
