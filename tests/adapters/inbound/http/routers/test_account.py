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
            ("POST", "/v1/users/me/delete"),
            ("DELETE", "/v1/sessions/current"),
        ):
            with self.subTest(path=path):
                response = self.client.request(method, path, json={"password": "p"})
                self.assert_problem(response, 401, "unauthenticated")
