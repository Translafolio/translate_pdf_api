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
