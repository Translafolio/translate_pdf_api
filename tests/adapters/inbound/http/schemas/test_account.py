"""Bodies about accounts and sessions."""

import secrets
from datetime import datetime
from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.account import (
    AccountDeletionBody,
    LoginBody,
    SessionBody,
    SignUpBody,
    UserBody,
)
from translate_pdf_api.domain.user import User

from .....support.factories import NOW
from .....support.schemas import SchemaTestCase

# Random, so that it can be searched for in representations.
_HIDDEN = secrets.token_hex(16)
_SIGN_UP = {"username": "name", "email": "a@b.cd", "password": "a" * 12}


class SignUpBodyTest(SchemaTestCase):
    """The limits of a new account."""

    def test_fields(self) -> None:
        """All are required."""
        self.assert_fields(SignUpBody, ["username", "email", "password"], {})

    def test_username(self) -> None:
        """3 to 64 safe characters, starting with a letter or digit."""
        self.assert_accepts(
            SignUpBody, _SIGN_UP, "username", "abc", "a" * 64, "9._-"
        )
        self.assert_refuses(
            SignUpBody,
            _SIGN_UP,
            "username",
            "ab",
            "a" * 65,
            "_ab",
            "a b",
            "abc\n",
            "äbc",
            5,
        )

    def test_email(self) -> None:
        """An address of 5 to 254 characters."""
        longest = "a" * 248 + "@b.com"
        self.assert_accepts(SignUpBody, _SIGN_UP, "email", "a@b.c", longest)
        self.assert_refuses(
            SignUpBody,
            _SIGN_UP,
            "email",
            "a@bc",
            "a" + longest,
            "a b@c.de",
            "a@@b.cd",
            "a\x00@b.cd",
        )

    def test_password(self) -> None:
        """12 to 128 characters, not only spaces."""
        self.assert_accepts(
            SignUpBody, _SIGN_UP, "password", "a" * 128, " " * 11 + "a"
        )
        self.assert_refuses(
            SignUpBody,
            _SIGN_UP,
            "password",
            "a" * 11,
            "a" * 129,
            " " * 12,
            "a" * 12 + "\x00",
            "a" * 12 + "\ud800",
        )

    def test_no_other_fields(self) -> None:
        """The contract is exact."""
        self.assert_refuses(SignUpBody, _SIGN_UP, "admin", True)

    def test_password_is_hidden(self) -> None:
        """Not even the representation of the body shows it."""
        self.assertNotIn("a" * 12, repr(SignUpBody(**_SIGN_UP)))


class PasswordBodiesTest(SchemaTestCase):
    """Sign-in and deletion accept any password that could exist."""

    def test_login(self) -> None:
        """A name and a password."""
        base = {"username": "a", "password": "b"}
        self.assert_fields(LoginBody, ["username", "password"], {"remember_me": False})
        self.assert_accepts(LoginBody, base, "remember_me", True, False)
        self.assert_refuses(LoginBody, base, "remember_me", "true", 1, None)
        for field, longest in (("username", 64), ("password", 128)):
            self.assert_accepts(LoginBody, base, field, "a" * longest)
            self.assert_refuses(
                LoginBody, base, field, "", "a" * (longest + 1), "a\x00"
            )
        body = LoginBody(username="a", password=_HIDDEN)
        self.assertNotIn(_HIDDEN, repr(body))

    def test_deletion(self) -> None:
        """Only the password."""
        self.assert_fields(AccountDeletionBody, ["password"], {})
        self.assert_refuses(
            AccountDeletionBody, {}, "password", "", "a" * 129, "a\n"
        )
        self.assertNotIn(_HIDDEN, repr(AccountDeletionBody(password=_HIDDEN)))


class AnswerBodiesTest(SchemaTestCase):
    """What comes back."""

    def test_user(self) -> None:
        """No password hash."""
        self.assert_fields(UserBody, ["id", "username", "email", "created_at"], {})
        user = User(uuid7(), "name", "a@b.cd", NOW)

        self.assertEqual(
            UserBody.from_domain(user).model_dump(),
            {"id": user.id, "username": "name", "email": "a@b.cd", "created_at": NOW},
        )

    def test_session(self) -> None:
        """The token stays out of representations."""
        self.assert_fields(SessionBody, ["token", "expires_at"], {})
        self.assertIs(SessionBody.model_fields["expires_at"].annotation, datetime)

        self.assertNotIn(_HIDDEN, repr(SessionBody(token=_HIDDEN, expires_at=NOW)))
