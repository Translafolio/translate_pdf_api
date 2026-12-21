"""Accounts, sessions and sign-in delays."""

from datetime import datetime, timedelta
from uuid import UUID

from translate_pdf_api.domain import user
from translate_pdf_api.domain.user import LoginRecord, Session, User, login_delay

from ..support.models import ModelTestCase


class UserModelsTest(ModelTestCase):
    """The shape of the models."""

    def test_limits(self) -> None:
        """How long sessions and failures last."""
        self.assertEqual(user.SESSION_LIFETIME, timedelta(days=7))
        self.assertEqual(user.FREE_LOGIN_ATTEMPTS, 5)
        self.assertEqual(user.MAX_LOGIN_DELAY, timedelta(minutes=15))
        self.assertEqual(user.LOGIN_FAILURE_MEMORY, timedelta(days=1))

    def test_models(self) -> None:
        """None of them holds a password or a token."""
        self.assert_dataclass(
            User,
            {"id": UUID, "username": str, "email": str, "created_at": datetime},
        )
        self.assert_dataclass(LoginRecord, {"user_id": UUID, "password_hash": str})
        self.assert_dataclass(
            Session,
            {"user_id": UUID, "token_sha256": bytes, "expires_at": datetime},
        )

    def test_login_delay(self) -> None:
        """Free tries, then doubling, up to the maximum."""
        cases = {0: 0, 4: 0, 5: 1, 6: 2, 7: 4, 14: 512, 15: 900, 1000: 900}
        for failures, seconds in cases.items():
            with self.subTest(failures=failures):
                self.assertEqual(login_delay(failures), timedelta(seconds=seconds))
