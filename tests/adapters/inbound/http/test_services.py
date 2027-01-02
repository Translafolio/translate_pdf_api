"""Sessions of requests."""

import unittest
from uuid import uuid7

from fastapi import Response

from translate_pdf_api.adapters.inbound.http.services import Services, SessionCookie
from translate_pdf_api.domain.user import Session

from ....support.api import AUTHORIZATION, ApiTestCase
from ....support.factories import NOW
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
                "password_recovery",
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
    """The token of a request."""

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

    def test_cookie(self) -> None:
        """The cookie's token is authenticated in a request that asks for it."""
        self.client.get(
            "/v1/users/me",
            headers={"Cookie": "__Host-session=token", "Session-Transport": "cookie"},
        )

        self.accounts.authenticate.assert_called_once_with("token")

    def test_cookie_alone(self) -> None:
        """Another site can send it, but not the header, so it doesn't count."""
        for headers in ({}, {"Session-Transport": "bearer"}):
            with self.subTest(headers=headers):
                response = self.client.get(
                    "/v1/users/me",
                    headers={"Cookie": "__Host-session=token", **headers},
                )
                self.assert_problem(response, 401, "unauthenticated")
        self.accounts.authenticate.assert_not_called()


class SessionCookieTest(unittest.TestCase):
    """The attributes that protect the cookie."""

    def _written(self, *, secure: bool) -> list[str]:
        response = Response()
        SessionCookie(secure=secure).write(
            response, "secret", Session(uuid7(), b"hash", NOW)
        )
        return response.headers["set-cookie"].split("; ")

    def test_https(self) -> None:
        """Only for this host, never for scripts or other sites."""
        name, *attributes = self._written(secure=True)

        self.assertEqual(name, "__Host-session=secret")
        self.assertEqual(
            sorted(attributes),
            [
                "HttpOnly",
                "Path=/",
                "SameSite=strict",
                "Secure",
                "expires=Fri, 02 Jan 2026 03:04:05 GMT",
            ],
        )

    def test_plain_http(self) -> None:
        """Browsers refuse the prefix and the flag there. The rest stays."""
        name, *attributes = self._written(secure=False)

        self.assertEqual(name, "session=secret")
        self.assertNotIn("Secure", attributes)
        self.assertLessEqual({"HttpOnly", "SameSite=strict"}, set(attributes))
