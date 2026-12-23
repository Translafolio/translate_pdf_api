"""Body limits and security headers."""

import unittest

from starlette.datastructures import Headers

from translate_pdf_api.adapters.inbound.http.middleware import content_length

from ....support.api import AUTHORIZATION, MAX_UPLOAD_BYTES, ApiTestCase

_LIMIT = 256 * 1024


class BodyLimitTest(ApiTestCase):
    """Only requests with files may be large."""

    def test_too_large(self) -> None:
        """Reading stops past the limit, also without a length header."""
        for content in (b" " * (_LIMIT + 1), iter([b" " * _LIMIT, b" "])):
            with self.subTest(content=type(content).__name__):
                response = self.client.post(
                    "/v1/users/me/delete",
                    content=content,
                    headers=AUTHORIZATION | {"Content-Type": "application/json"},
                )
                self.assert_problem(response, 413, "request_too_large")

    def test_at_the_limit(self) -> None:
        """The last allowed byte still counts."""
        body = b'{"password": "a"}'.ljust(_LIMIT)

        response = self.client.post(
            "/v1/users/me/delete",
            content=body,
            headers=AUTHORIZATION | {"Content-Type": "application/json"},
        )

        self.assertEqual(response.status_code, 204, response.text)

    def test_uploads_have_their_own_limit(self) -> None:
        """Files are measured by the routes that take them."""
        response = self.client.post(
            "/v1/files",
            content=b" " * (MAX_UPLOAD_BYTES + 1),
            headers=AUTHORIZATION
            | {"Content-Type": "application/pdf", "X-File-Name": "a.pdf"},
        )

        self.assert_problem(response, 413, "file_too_large")

        for tool in ("merge", "split", "compress", "rotate", "arrange", "images-to-pdf"):
            with self.subTest(tool=tool):
                response = self.client.post(
                    f"/v1/tools/{tool}",
                    files=[("files", b" " * (MAX_UPLOAD_BYTES + 1))],
                    headers=AUTHORIZATION,
                )
                self.assert_problem(response, 413, "file_too_large")


class SecurityHeadersTest(ApiTestCase):
    """Every answer is private."""

    def test_headers(self) -> None:
        """On successes and on errors."""
        for path in ("/v1/health", "/v1/nothing"):
            with self.subTest(path=path):
                headers = self.client.get(path).headers
                self.assertEqual(headers["cache-control"], "no-store")
                self.assertEqual(headers["x-content-type-options"], "nosniff")
                self.assertEqual(
                    headers["content-security-policy"], "default-src 'none'; sandbox"
                )


class ContentLengthTest(unittest.TestCase):
    """Only digits count."""

    def test_values(self) -> None:
        """Anything else is no length."""
        cases = {"0": 0, "12": 12, "": None, "-1": None, "1.5": None, "²": None}
        for value, expected in cases.items():
            with self.subTest(value=value):
                headers = Headers(
                    raw=[(b"content-length", value.encode("latin-1"))]
                )
                self.assertEqual(content_length(headers), expected)
        self.assertIsNone(content_length(Headers()))
