"""What the class names of provider errors mean."""

import unittest

from litellm import exceptions

from translate_pdf_api.adapters.outbound.translate_pdf import provider_errors
from translate_pdf_api.adapters.outbound.translate_pdf.provider_errors import (
    provider_cause,
)
from translate_pdf_api.domain.run import RunError, RunErrorCause

_STEPS = (RunError.OCR_FAILED, RunError.TRANSLATION_FAILED, RunError.RENDERING_FAILED)
_KINDS = {
    "AuthenticationError": RunErrorCause.PROVIDER_AUTH_FAILED,
    "PermissionDeniedError": RunErrorCause.PROVIDER_AUTH_FAILED,
    "NotFoundError": RunErrorCause.MODEL_NOT_FOUND,
    "RateLimitError": RunErrorCause.RATE_LIMITED,
    "BudgetExceededError": RunErrorCause.RATE_LIMITED,
    "PaymentRequiredError": RunErrorCause.RATE_LIMITED,
    "APIConnectionError": RunErrorCause.PROVIDER_UNAVAILABLE,
    "Timeout": RunErrorCause.PROVIDER_UNAVAILABLE,
    "ServiceUnavailableError": RunErrorCause.PROVIDER_UNAVAILABLE,
    "InternalServerError": RunErrorCause.PROVIDER_UNAVAILABLE,
    "BadGatewayError": RunErrorCause.PROVIDER_UNAVAILABLE,
    "ContextWindowExceededError": RunErrorCause.CONTEXT_TOO_LONG,
    "ContentPolicyViolationError": RunErrorCause.CONTENT_REFUSED,
    "BadRequestError": RunErrorCause.REQUEST_REJECTED,
    "UnprocessableEntityError": RunErrorCause.REQUEST_REJECTED,
    "UnsupportedParamsError": RunErrorCause.REQUEST_REJECTED,
    "APIError": RunErrorCause.PROVIDER_ERROR,
    "APIResponseValidationError": RunErrorCause.PROVIDER_ERROR,
}


class ProviderCauseTest(unittest.TestCase):
    """The provider's part in a failure."""

    def test_every_kind(self) -> None:
        """In each step that calls a model."""
        for kind, cause in _KINDS.items():
            for error in _STEPS:
                with self.subTest(kind=kind, error=error):
                    self.assertEqual(provider_cause(error, kind), cause)

    def test_nothing_else_is_known(self) -> None:
        """A new kind is added here too, and every cause can happen."""
        self.assertEqual(provider_errors._CAUSES, _KINDS)
        self.assertEqual(set(_KINDS.values()), set(RunErrorCause))

    def test_kinds_exist(self) -> None:
        """The installed LiteLLM still has a class of each name."""
        for kind in _KINDS:
            with self.subTest(kind=kind):
                self.assertTrue(issubclass(getattr(exceptions, kind), Exception))

    def test_not_the_provider(self) -> None:
        """A step can also fail on its own."""
        for kind in ("ValueError", "ReadError", ""):
            with self.subTest(kind=kind):
                self.assertIsNone(provider_cause(RunError.OCR_FAILED, kind))

    def test_not_a_step(self) -> None:
        """Other failures are not the provider's, whatever their kind."""
        for error in set(RunError) - set(_STEPS):
            with self.subTest(error=error):
                self.assertIsNone(provider_cause(error, "AuthenticationError"))


class DiagnosticTest(unittest.TestCase):
    def test_wrapped_error(self) -> None:
        from types import SimpleNamespace

        error = exceptions.APIError(
            status_code=500,
            message="secret document",
            llm_provider="openai",
            model="private",
            body={
                "error": {
                    "message": "billing_mode requires paygo: private",
                    "code": "invalid_request_error",
                    "param": "billing_mode",
                }
            },
        )
        error.response = SimpleNamespace(status_code=402, headers={"retry-after": "45"})
        wrapper = RuntimeError("private")
        wrapper.__cause__ = error
        self.assertEqual(
            provider_errors.provider_diagnostic(
                RunError.OCR_FAILED, "RuntimeError", wrapper
            ),
            {
                "kind": "APIError",
                "code": "invalid_request_error",
                "parameter": "billing_mode",
                "status": 402,
                "retry_after": 45,
                "reason": "billing_mode",
            },
        )

    def test_fallbacks(self) -> None:
        for status, message, reason in [
            (402, "private", "insufficient_credit"),
            (400, "Model does not support image inputs", "image_unsupported"),
            (422, "response_format is not supported", "schema_unsupported"),
            (503, "private", "upstream_failure"),
            (499, "private", None),
        ]:
            error = exceptions.APIError(status, message, "openai", "m")
            result = provider_errors.provider_diagnostic(
                RunError.OCR_FAILED, "APIError", error
            )
            self.assertEqual(
                result,
                {
                    "kind": "APIError",
                    "code": None,
                    "parameter": None,
                    "status": status,
                    "reason": reason,
                    "retry_after": None,
                },
            )
        wrapper = RuntimeError("secret")
        wrapper.__cause__ = wrapper
        self.assertEqual(
            provider_errors.provider_diagnostic(
                RunError.TRANSLATION_FAILED, "APIResponseValidationError", wrapper
            ),
            {
                "kind": "APIResponseValidationError",
                "code": None,
                "parameter": None,
                "status": None,
                "reason": "invalid_response",
                "retry_after": None,
            },
        )
