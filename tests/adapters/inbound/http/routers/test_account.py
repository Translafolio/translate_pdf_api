"""Routes for accounts and sessions."""

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.user import Session, User

from .....support.api import AUTHORIZATION, ApiTestCase
from .....support.factories import NOW

_SIGN_UP = {
    "username": "name",
    "email": "a@example.com",
    "password": "twelve letters",
}


class AccountRoutesTest(ApiTestCase):
    """Sign-up, sign-in, sign-out and deletion."""

    def setUp(self) -> None:
        """A signed-in user."""
        super().setUp()
        self.user = User(self.session.user_id, "name", "a@example.com", NOW)
        self.accounts.sign_up.return_value = self.user
        self.accounts.get_user.return_value = self.user
        self.body = {
            "id": str(self.user.id),
            "username": "name",
            "email": "a@example.com",
            "created_at": "2026-01-02T03:04:05Z",
        }

    def test_create_user(self) -> None:
        """The answer never holds the password."""
        response = self.client.post("/v1/users", json=_SIGN_UP)

        self.assertEqual((response.status_code, response.json()), (201, self.body))
        self.accounts.sign_up.assert_called_once_with(
            "name", "a@example.com", "twelve letters"
        )

    def test_password_reset_request_is_generic(self) -> None:
        """The HTTP answer does not depend on account lookup or mail delivery."""
        response = self.client.post("/v1/password-resets", json={"email": "a@example.com"})

        self.assertEqual((response.status_code, response.content), (202, b""))
        self.password_recovery.request.assert_called_once_with("a@example.com", "testclient")

    def test_password_reset_confirmation(self) -> None:
        """A reset token and new password are passed to the use case."""
        token = "a" * 43
        response = self.client.post(
            "/v1/password-resets/confirm",
            json={"token": token, "new_password": "twelve letters"},
        )

        self.assertEqual((response.status_code, response.content), (204, b""))
        self.password_recovery.confirm.assert_called_once_with(token, "twelve letters")

    def test_password_recovery_unconfigured(self) -> None:
        """The feature is unavailable until SMTP is configured."""
        from dataclasses import replace

        self.app.state.services = replace(self.app.state.services, password_recovery=None)
        for path, body in (
            ("/v1/password-resets", {"email": "a@example.com"}),
            ("/v1/password-resets/confirm", {"token": "a" * 43, "new_password": "twelve letters"}),
        ):
            with self.subTest(path=path):
                self.assert_problem(self.client.post(path, json=body), 503, "unavailable")

    def test_current_user(self) -> None:
        """The account of the token."""
        response = self.client.get("/v1/users/me", headers=AUTHORIZATION)

        self.assertEqual((response.status_code, response.json()), (200, self.body))

    def test_delete_current_user(self) -> None:
        """The password is passed on."""
        response = self.client.post(
            "/v1/users/me/delete", json={"password": "p"}, headers=AUTHORIZATION
        )

        self.assertEqual((response.status_code, response.content), (204, b""))
        self.accounts.delete.assert_called_once_with(self.session.user_id, "p")

    def test_create_session(self) -> None:
        """The token and its expiry."""
        self.accounts.sign_in.return_value = (
            "secret",
            Session(self.user.id, b"hash", NOW),
        )

        response = self.client.post(
            "/v1/sessions", json={"username": "name", "password": "p"}
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json(), {"token": "secret", "expires_at": "2026-01-02T03:04:05Z"}
        )
        self.accounts.sign_in.assert_called_once_with("name", "p", remember_me=False)

    def test_create_remembered_session(self) -> None:
        """Asking to be remembered is passed on."""
        self.accounts.sign_in.return_value = (
            "secret",
            Session(self.user.id, b"hash", NOW),
        )

        response = self.client.post(
            "/v1/sessions",
            json={"username": "name", "password": "p", "remember_me": True},
        )

        self.assertEqual(response.status_code, 201)
        self.accounts.sign_in.assert_called_once_with("name", "p", remember_me=True)

    def test_create_cookie_session(self) -> None:
        """The token is only in the cookie, out of reach of the page's scripts."""
        self.accounts.sign_in.return_value = (
            "secret",
            Session(self.user.id, b"hash", NOW),
        )

        response = self.client.post(
            "/v1/sessions",
            json={"username": "name", "password": "p"},
            headers={"Session-Transport": "cookie"},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json(), {"token": None, "expires_at": "2026-01-02T03:04:05Z"}
        )
        self.assertTrue(
            response.headers["set-cookie"].startswith("__Host-session=secret;")
        )

    def test_unknown_transport(self) -> None:
        """Refused before the password is checked."""
        response = self.client.post(
            "/v1/sessions",
            json={"username": "name", "password": "p"},
            headers={"Session-Transport": "pigeon"},
        )

        self.assert_problem(response, 422, "invalid_request")
        self.accounts.sign_in.assert_not_called()

    def test_change_password(self) -> None:
        """Both passwords are passed on with the session that stays."""
        response = self.client.put(
            "/v1/users/me/password",
            json={"current_password": "p", "new_password": "twelve letters"},
            headers=AUTHORIZATION,
        )

        self.assertEqual((response.status_code, response.content), (204, b""))
        self.accounts.change_password.assert_called_once_with(
            self.session, "p", "twelve letters"
        )

    def test_change_to_a_weak_password(self) -> None:
        """The rules of a new account apply, and the answer doesn't repeat it."""
        response = self.client.put(
            "/v1/users/me/password",
            json={"current_password": "p", "new_password": "too-short"},
            headers=AUTHORIZATION,
        )

        self.assert_problem(response, 422, "invalid_request")
        self.assertNotIn("too-short", response.text)
        self.accounts.change_password.assert_not_called()

    def test_ending_removes_the_cookie(self) -> None:
        """Signing out, here or everywhere, and deleting the account."""
        for method, path in (
            ("DELETE", "/v1/sessions/current"),
            ("DELETE", "/v1/sessions"),
            ("POST", "/v1/users/me/delete"),
        ):
            with self.subTest(path=path):
                response = self.client.request(
                    method, path, json={"password": "p"}, headers=AUTHORIZATION
                )
                self.assertEqual(response.status_code, 204)
                cookie = response.headers["set-cookie"]
                self.assertTrue(cookie.startswith('__Host-session="";'), cookie)
                self.assertIn("Max-Age=0", cookie)
        self.accounts.sign_out_everywhere.assert_called_once_with(self.session.user_id)

    def test_delete_current_session(self) -> None:
        """The session of the token ends."""
        response = self.client.delete("/v1/sessions/current", headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 204)
        self.accounts.sign_out.assert_called_once_with(self.session)

    def test_refusal(self) -> None:
        """Errors of the use case reach the client."""
        self.accounts.sign_up.side_effect = ApplicationError(
            ProblemCode.USERNAME_TAKEN, "Taken"
        )

        response = self.client.post("/v1/users", json=_SIGN_UP)

        self.assert_problem(response, 409, "username_taken")

    def test_secured_routes(self) -> None:
        """All but signing up and in need a token."""
        for method, path in (
            ("GET", "/v1/users/me"),
            ("PUT", "/v1/users/me/password"),
            ("POST", "/v1/users/me/delete"),
            ("DELETE", "/v1/sessions"),
            ("DELETE", "/v1/sessions/current"),
        ):
            with self.subTest(path=path):
                response = self.client.request(method, path, json={"password": "p"})
                self.assert_problem(response, 401, "unauthenticated")
