"""Sessions of requests."""

from translate_pdf_api.adapters.inbound.http.services import Services

from ....support.api import AUTHORIZATION, ApiTestCase
from ....support.models import ModelTestCase


class ServicesModelTest(ModelTestCase):
    """What the routes are given."""

    def test_fields(self) -> None:
        """One entry for each use case and limit."""
        self.assertTrue(Services.__dict__["__dataclass_params__"].frozen)
        self.assertEqual(
            list(Services.__annotations__),
            [
                "accounts",
                "llm",
                "files",
                "folders",
                "runs",
                "token_usage",
                "editing",
                "text_extractions",
                "live",
                "languages",
                "tools",
                "is_healthy",
                "max_upload_bytes",
                "upload_slots",
                "result_slots",
                "spool",
                "session_cookie",
            ],
        )


class SessionTest(ApiTestCase):
    """The bearer token of a request."""

    def test_token(self) -> None:
        """The token after "Bearer" is authenticated."""
        self.accounts.get_user.side_effect = RuntimeError

        self.client.get("/v1/users/me", headers=AUTHORIZATION)

        self.accounts.authenticate.assert_called_once_with("token")
        self.accounts.get_user.assert_called_once_with(self.session.user_id)

    def test_no_token(self) -> None:
        """Missing and other schemes ask for a sign-in."""
        for headers in ({}, {"Authorization": "Basic dXNlcg=="}):
            with self.subTest(headers=headers):
                response = self.client.get("/v1/users/me", headers=headers)
                self.assert_problem(response, 401, "unauthenticated")
        self.accounts.authenticate.assert_not_called()
