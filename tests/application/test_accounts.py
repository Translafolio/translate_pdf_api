"""Sign-up, sign-in, sessions and deletion."""

import hashlib
import unittest
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid7

from translate_pdf_api.application.accounts import Accounts, unauthenticated
from translate_pdf_api.application.ports import PasswordHasher, UserStore
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.user import (
    LOGIN_FAILURE_MEMORY,
    SESSION_LIFETIME,
    LoginRecord,
    Session,
    User,
    login_delay,
)

from ..support.factories import NOW


class AccountsTestCase(unittest.TestCase):
    """An account exists, and nothing is blocked."""

    def setUp(self) -> None:
        """Replace the store and the hasher."""
        self.users = Mock(spec=UserStore)
        self.passwords = Mock(spec=PasswordHasher)
        self.login = LoginRecord(uuid7(), "stored-hash")
        self.users.find_login.return_value = self.login
        self.users.login_blocked_until.return_value = None
        self.users.record_login_attempt.return_value = None
        self.passwords.verify.return_value = True
        self.accounts = Accounts(
            self.users, self.passwords, lambda: NOW, signup_enabled=True
        )

    def assert_refused(self, caught: ApplicationError, code: ProblemCode) -> None:
        """Check the code of a refusal."""
        self.assertEqual(caught.code, code)


class SignUpTest(AccountsTestCase):
    """New accounts."""

    def test_stores_only_the_hash(self) -> None:
        """The password itself never reaches the store."""
        user = self.accounts.sign_up("name", "a@example.com", "a long password")

        self.assertIs(user, self.users.create_user.return_value)
        self.users.create_user.assert_called_once_with(
            "name", "a@example.com", self.passwords.hash.return_value
        )

    def test_disabled(self) -> None:
        """Nothing is hashed or stored."""
        accounts = Accounts(
            self.users, self.passwords, lambda: NOW, signup_enabled=False
        )

        with self.assertRaises(ApplicationError) as caught:
            accounts.sign_up("name", "a@example.com", "a long password")

        self.assert_refused(caught.exception, ProblemCode.SIGNUP_DISABLED)
        self.passwords.hash.assert_not_called()
        self.users.create_user.assert_not_called()


class SignInTest(AccountsTestCase):
    """Sessions and blocked sign-ins."""

    def test_creates_a_session(self) -> None:
        """The store gets the hash of the token and the expiry."""
        token, session = self.accounts.sign_in("name", "password")

        digest = hashlib.sha256(token.encode()).digest()
        self.assertEqual(
            session, Session(self.login.user_id, digest, NOW + SESSION_LIFETIME)
        )
        self.users.create_session.assert_called_once_with(session, "stored-hash")
        self.passwords.verify.assert_called_once_with("password", "stored-hash")
        self.users.record_login_attempt.assert_called_once_with(
            "name", failed=False, delay=login_delay, memory=LOGIN_FAILURE_MEMORY
        )

    def test_tokens_differ(self) -> None:
        """Every sign-in has a token of its own."""
        first, _ = self.accounts.sign_in("name", "password")
        second, _ = self.accounts.sign_in("name", "password")

        self.assertNotEqual(first, second)

    def test_wrong_password_or_name(self) -> None:
        """Both count a failure and get the same answer."""
        for login, verified in ((self.login, False), (None, False), (None, True)):
            with self.subTest(login=login, verified=verified):
                self.users.find_login.return_value = login
                self.passwords.verify.return_value = verified

                with self.assertRaises(ApplicationError) as caught:
                    self.accounts.sign_in("name", "password")

                self.assert_refused(caught.exception, ProblemCode.INVALID_LOGIN)
                self.assertTrue(
                    self.users.record_login_attempt.call_args.kwargs["failed"]
                )
        self.users.create_session.assert_not_called()

    def test_blocked_before_the_check(self) -> None:
        """No password is checked, and the wait is rounded up."""
        cases = {2.5: 3, 0.0: 1, -1.0: 1, 60.0: 60}
        for remaining, retry_after in cases.items():
            with self.subTest(remaining=remaining):
                self.users.login_blocked_until.return_value = NOW + timedelta(
                    seconds=remaining
                )

                with self.assertRaises(ApplicationError) as caught:
                    self.accounts.sign_in("name", "password")

                self.assert_refused(caught.exception, ProblemCode.TOO_MANY_ATTEMPTS)
                self.assertEqual(caught.exception.retry_after_seconds, retry_after)
        self.passwords.verify.assert_not_called()

    def test_blocked_meanwhile(self) -> None:
        """A right password does not get past a block that started during its check."""
        self.users.record_login_attempt.return_value = NOW + timedelta(seconds=4)

        with self.assertRaises(ApplicationError) as caught:
            self.accounts.sign_in("name", "password")

        self.assert_refused(caught.exception, ProblemCode.TOO_MANY_ATTEMPTS)
        self.users.create_session.assert_not_called()

    def test_password_changed_meanwhile(self) -> None:
        """The old password gets no session, even if it was right when it was checked."""
        self.users.create_session.return_value = False

        with self.assertRaises(ApplicationError) as caught:
            self.accounts.sign_in("name", "password")

        self.assert_refused(caught.exception, ProblemCode.INVALID_LOGIN)


class ChangePasswordTest(AccountsTestCase):
    """A new password for a signed-in user."""

    def setUp(self) -> None:
        """The user has a session."""
        super().setUp()
        self.session = Session(self.login.user_id, b"hash", NOW)
        self.users.get_user.return_value = User(
            self.login.user_id, "name", "a@example.com", NOW
        )

    def test_stores_only_the_hash(self) -> None:
        """It replaces the hash that was checked."""
        self.accounts.change_password(self.session, "password", "a new password")

        self.passwords.verify.assert_called_once_with("password", "stored-hash")
        self.passwords.hash.assert_called_once_with("a new password")
        self.users.change_password.assert_called_once_with(
            self.session, "stored-hash", self.passwords.hash.return_value
        )

    def test_needs_the_current_one(self) -> None:
        """A token alone changes nothing, and a wrong try counts as a failure."""
        self.passwords.verify.return_value = False

        with self.assertRaises(ApplicationError) as caught:
            self.accounts.change_password(self.session, "wrong", "a new password")

        self.assert_refused(caught.exception, ProblemCode.INVALID_LOGIN)
        self.assertTrue(self.users.record_login_attempt.call_args.kwargs["failed"])
        self.users.change_password.assert_not_called()

    def test_changed_meanwhile(self) -> None:
        """Another request was first."""
        self.users.change_password.return_value = False

        with self.assertRaises(ApplicationError) as caught:
            self.accounts.change_password(self.session, "password", "a new password")

        self.assert_refused(caught.exception, ProblemCode.INVALID_LOGIN)


class SessionTest(AccountsTestCase):
    """Using, ending and deleting."""

    def test_authenticate(self) -> None:
        """A token is looked up by its hash."""
        session = self.accounts.authenticate("token")

        self.assertIs(session, self.users.find_session.return_value)
        self.users.find_session.assert_called_once_with(
            hashlib.sha256(b"token").digest()
        )

    def test_authenticate_unknown_token(self) -> None:
        """Unknown and expired tokens ask for a sign-in."""
        self.users.find_session.return_value = None

        with self.assertRaises(ApplicationError) as caught:
            self.accounts.authenticate("token")

        self.assert_refused(caught.exception, ProblemCode.UNAUTHENTICATED)

    def test_is_active_and_sign_out(self) -> None:
        """Both use the hash of the session."""
        session = Session(uuid7(), b"hash", NOW)

        self.assertTrue(self.accounts.is_active(session))
        self.users.find_session.return_value = None
        self.assertFalse(self.accounts.is_active(session))
        self.accounts.sign_out(session)

        self.users.delete_session.assert_called_once_with(b"hash")

    def test_sign_out_everywhere(self) -> None:
        """All sessions of the account."""
        user_id = uuid7()

        self.accounts.sign_out_everywhere(user_id)

        self.users.delete_sessions.assert_called_once_with(user_id)

    def test_get_user(self) -> None:
        """The account of the ID."""
        user_id = uuid7()

        self.assertIs(
            self.accounts.get_user(user_id), self.users.get_user.return_value
        )
        self.users.get_user.assert_called_once_with(user_id)

    def test_delete_needs_the_password(self) -> None:
        """A token alone deletes nothing."""
        user = User(self.login.user_id, "name", "a@example.com", NOW)
        self.users.get_user.return_value = user

        self.accounts.delete(user.id, "password")
        self.users.delete_user.assert_called_once_with(user.id)
        self.users.find_login.assert_called_with("name")

        self.users.delete_user.reset_mock()
        self.passwords.verify.return_value = False
        with self.assertRaises(ApplicationError):
            self.accounts.delete(user.id, "wrong")
        self.users.delete_user.assert_not_called()

    def test_unauthenticated(self) -> None:
        """The answer to every bad token."""
        error = unauthenticated()

        self.assertEqual(
            (error.code, error.title),
            (ProblemCode.UNAUTHENTICATED, "Sign in first"),
        )
