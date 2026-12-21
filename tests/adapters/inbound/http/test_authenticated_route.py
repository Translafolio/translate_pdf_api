"""The token is judged before the request."""

from translate_pdf_api.application.accounts import unauthenticated

from ....support.api import AUTHORIZATION, ApiTestCase

_NOT_JSON = {"Content-Type": "application/json"}


class AuthenticatedRouteTest(ApiTestCase):
    """An invalid body on secured and open routes."""

    def test_without_a_token(self) -> None:
        """Someone who has not signed in learns nothing about the body."""
        response = self.client.post(
            "/v1/llm-credentials", content=b"{", headers=_NOT_JSON
        )

        self.assert_problem(response, 401, "unauthenticated")
        self.assertEqual(response.headers["www-authenticate"], "Bearer")

    def test_with_a_bad_token(self) -> None:
        """The token is checked as usual."""
        self.accounts.authenticate.side_effect = unauthenticated()

        response = self.client.put("/v1/llm-settings", json={}, headers=AUTHORIZATION)

        self.assert_problem(response, 401, "unauthenticated")

    def test_with_a_token(self) -> None:
        """The user is told what is wrong."""
        response = self.client.post(
            "/v1/llm-credentials", json={}, headers=AUTHORIZATION
        )

        self.assert_problem(response, 422, "invalid_request")

    def test_open_route(self) -> None:
        """Signing up needs no token."""
        response = self.client.post("/v1/users", json={})

        self.assert_problem(response, 422, "invalid_request")
        self.accounts.authenticate.assert_not_called()
