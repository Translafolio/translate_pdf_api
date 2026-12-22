"""Every error has the format of the contract."""

from collections.abc import Coroutine
from unittest.mock import Mock

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError

from translate_pdf_api.adapters.inbound.http import problems
from translate_pdf_api.domain.errors import ApplicationError, FieldError, ProblemCode

from ....support.api import AUTHORIZATION, ApiTestCase

_STATUSES = {
    401: ["unauthenticated", "invalid_login"],
    403: ["signup_disabled"],
    404: ["not_found", "result_unavailable"],
    409: [
        "username_taken",
        "email_taken",
        "credential_name_taken",
        "credential_in_use",
        "llm_settings_required",
        "run_active",
        "run_finished",
        "too_many_active_runs",
        "result_not_ready",
        "storage_full",
        "folder_name_taken",
        "too_many_folders",
    ],
    413: ["file_too_large", "request_too_large"],
    415: ["unsupported_media_type"],
    422: [
        "invalid_request",
        "api_key_required",
        "endpoint_not_allowed",
        "unknown_credential",
        "invalid_pdf",
        "invalid_image",
        "unknown_language",
        "page_out_of_range",
    ],
    429: ["too_many_attempts", "too_many_streams"],
    500: ["internal_error"],
    503: ["unavailable"],
}


class ProblemsTest(ApiTestCase):
    """Errors from the use cases, the framework and crashes."""

    def test_status_of_every_code(self) -> None:
        """Each code always has the same status."""
        expected = {code: status for status, codes in _STATUSES.items() for code in codes}

        self.assertEqual(sorted(expected), sorted(code.value for code in ProblemCode))
        for code in ProblemCode:
            with self.subTest(code=code):
                self.glossary.languages.side_effect = ApplicationError(code, "Title")
                response = self.client.get("/v1/languages")
                body = self.assert_problem(response, expected[code.value], code.value)
                self.assertEqual((body["title"], body["errors"]), ("Title", []))
                self.assertEqual(
                    "www-authenticate" in response.headers,
                    expected[code.value] == 401,
                )
                self.assertNotIn("retry-after", response.headers)

    def test_details(self) -> None:
        """Field errors and the time to wait."""
        self.glossary.languages.side_effect = ApplicationError(
            ProblemCode.UNAVAILABLE,
            "Later",
            errors=(FieldError("a", "b"),),
            retry_after_seconds=7,
        )

        response = self.client.get("/v1/languages")

        body = self.assert_problem(response, 503, "unavailable")
        self.assertEqual(body["errors"], [{"field": "a", "message": "b"}])
        self.assertEqual(response.headers["retry-after"], "7")

    def test_impossible_id(self) -> None:
        """Something that can't be an ID does not exist."""
        response = self.client.get("/v1/files/abc", headers=AUTHORIZATION)

        self.assert_problem(response, 404, "not_found")

    def test_invalid_request(self) -> None:
        """At most a hundred errors, without the values that were sent."""
        body = {"title": "a", "aliases": ["secret\u0000"] * 50} | {
            f"extra{n}": "secret" for n in range(100)
        }

        response = self.client.post("/v1/series", json=body, headers=AUTHORIZATION)

        errors = self.assert_problem(response, 422, "invalid_request")["errors"]
        if not isinstance(errors, list):
            self.fail("No list of errors")
        self.assertEqual(len(errors), 100)
        self.assertEqual(errors[0]["field"], "aliases.0")
        self.assertNotIn("secret", response.text)

    def test_unparsable_body(self) -> None:
        """A body that can't be read at all."""
        response = self.client.post(
            "/v1/sessions",
            content=b"\xff",
            headers={"Content-Type": "application/json"},
        )

        self.assert_problem(response, 422, "invalid_request")

    def test_framework_errors(self) -> None:
        """Unknown paths and methods, and other refusals of the framework."""
        self.assert_problem(self.client.get("/v1/nothing"), 404, "not_found")
        response = self.client.patch("/v1/health")
        self.assert_problem(response, 405, "invalid_request")
        self.assertEqual(response.headers["allow"], "GET")
        self.glossary.languages.side_effect = HTTPException(400)
        self.assert_problem(
            self.client.get("/v1/languages"), 422, "invalid_request"
        )
        self.glossary.languages.side_effect = HTTPException(406)
        self.assert_problem(
            self.client.get("/v1/languages"), 406, "invalid_request"
        )

    def test_crash(self) -> None:
        """Nothing internal is shown."""
        self.glossary.languages.side_effect = RuntimeError("secret")

        response = self.client.get("/v1/languages")

        body = self.assert_problem(response, 500, "internal_error")
        self.assertEqual(body["title"], "Something went wrong")

    def test_descriptions(self) -> None:
        """What routes declare in the contract."""
        self.assertEqual(
            problems.problems(401),
            {
                401: {
                    "description": "An error.",
                    "content": {"application/problem+json": {}},
                }
            },
        )


class HandlerTest(ApiTestCase):
    """Each handler only answers its own kind of error."""

    def test_other_errors_pass_on(self) -> None:
        """A wrong registration is not hidden."""
        handlers = self.app.exception_handlers
        for kind in (ApplicationError, RequestValidationError, HTTPException):
            with self.subTest(kind=kind.__name__):
                handler = next(
                    value
                    for key, value in handlers.items()
                    if isinstance(key, type) and key.__name__ == kind.__name__
                )
                outcome = handler(Mock(), KeyError())
                if not isinstance(outcome, Coroutine):
                    self.fail("The handlers are coroutines")
                with self.assertRaises(KeyError):
                    outcome.send(None)
