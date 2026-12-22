"""What a provider's answer means, from the class name of LiteLLM's exception.

Only the class name crosses from the SDK's process: provider messages can quote the
document, so they are never kept.
"""

from ....domain.run import RunError, RunErrorCause

_STEP_ERRORS = frozenset(
    {RunError.OCR_FAILED, RunError.TRANSLATION_FAILED, RunError.RENDERING_FAILED}
)

_CAUSES = {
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


def provider_cause(error: RunError, kind: str) -> RunErrorCause | None:
    """Return the provider's part in a failed step, or None when it had none."""
    if error not in _STEP_ERRORS:
        return None
    return _CAUSES.get(kind)
