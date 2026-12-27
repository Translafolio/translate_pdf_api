"""Classify provider failures before they leave the isolated SDK process."""

from collections.abc import Mapping

from ....domain.run import ProviderDiagnostic, ProviderReason, RunError, RunErrorCause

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


# Match only fixed phrases. Even a provider's "code" may contain arbitrary text.
_HINTS: dict[ProviderReason, tuple[str, ...]] = {
    "billing_mode": (
        "billing mode",
        "subscription only",
        "subscription-only",
        "paygo required",
    ),
    "insufficient_credit": (
        "insufficient quota",
        "billing hard limit reached",
        "insufficient funds",
        "insufficient balance",
        "insufficient credit",
        "out of credits",
        "payment required",
        "credit balance is too low",
    ),
    "image_unsupported": (
        "does not support image",
        "doesn't support image",
        "images are not supported",
        "image input is not supported",
        "does not support vision",
        "image url is only supported by certain models",
        "unsupported image input",
        "text-only model",
    ),
    "invalid_image": ("invalid image", "image too large", "unsupported image format"),
    "schema_unsupported": (
        "invalid json schema",
        "invalid schema",
        "unsupported response format",
        "response format is not supported",
        "response format of type",
        "does not support structured output",
        "json schema is not supported",
    ),
    "invalid_key": ("invalid api key", "incorrect api key"),
    "model_unavailable": (
        "model not found",
        "no endpoints found",
        "model is unavailable",
    ),
    "rate_limit": ("rate limit exceeded", "too many requests"),
    "context_limit": ("context length exceeded", "maximum context length"),
    "payload_too_large": ("request too large", "payload too large"),
}
_STATUS_HINTS: dict[int, ProviderReason] = {
    401: "invalid_key",
    402: "insufficient_credit",
    403: "access_denied",
    413: "payload_too_large",
    429: "rate_limit",
}


_CODES = frozenset(
    {
        "insufficient_quota",
        "insufficient_balance",
        "insufficient_credits",
        "payment_required",
        "invalid_api_key",
        "invalid_request_error",
        "model_not_found",
        "model_not_supported",
        "rate_limit_exceeded",
        "context_length_exceeded",
        "content_policy_violation",
        "invalid_image",
        "invalid_image_format",
        "image_too_large",
        "unsupported_image_input",
        "unsupported_parameter",
        "unsupported_value",
        "invalid_value",
        "invalid_json_schema",
        "billing_hard_limit_reached",
        "invalid_billing_mode",
        "permission_denied",
        "server_error",
        "service_unavailable",
        "provider_error",
        "timeout",
    }
)
_PARAMETERS = frozenset(
    {
        "model",
        "billing_mode",
        "response_format",
        "response_format.json_schema",
        "image_url",
        "messages",
        "max_tokens",
        "max_completion_tokens",
        "temperature",
        "stream",
        "stream_options",
        "reasoning_effort",
        "tools",
    }
)


def _known(value: object, allowed: frozenset[str]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _reason(
    values: tuple[object, ...], status: int | None, kind: str
) -> ProviderReason | None:
    for value in values:
        if isinstance(value, str):
            text = value[:4096].casefold().replace("_", " ")
            for reason, markers in _HINTS.items():
                if any(marker in text for marker in markers):
                    return reason
    if kind == "APIResponseValidationError":
        return "invalid_response"
    if status is not None and status >= 500:
        return "upstream_failure"
    return _STATUS_HINTS.get(status or 0)


def provider_diagnostic(
    step: RunError, kind: str, error: Exception
) -> ProviderDiagnostic | None:
    """Follow explicit SDK wrappers. Never serialize exception text or headers."""
    current: BaseException = error
    for _ in range(8):
        if type(current).__name__ in _CAUSES:
            kind = type(current).__name__
            break
        if current.__cause__ is None:
            break
        current = current.__cause__
    if provider_cause(step, kind) is None:
        return None
    response = getattr(current, "response", None)
    status = getattr(response, "status_code", None) or getattr(
        current, "status_code", None
    )
    if not isinstance(status, int) or not 400 <= status <= 599:
        status = None
    headers = getattr(response, "headers", {})
    delay = headers.get("retry-after") if isinstance(headers, Mapping) else None
    retry = None
    if (
        isinstance(delay, str)
        and len(delay) <= 5
        and delay.isdecimal()
        and int(delay) <= 86400
    ):
        retry = int(delay)
    body = getattr(current, "body", None)
    if isinstance(body, Mapping):
        body = body.get("error", body)
    fields = body if isinstance(body, Mapping) else {}
    code = fields.get("code") or getattr(current, "code", None)
    parameter = fields.get("param") or getattr(current, "param", None)
    values = (code, fields.get("message"), getattr(current, "message", None))
    return ProviderDiagnostic(
        kind=kind,
        code=_known(code, _CODES),
        parameter=_known(parameter, _PARAMETERS),
        status=status,
        reason=_reason(values, status, kind),
        retry_after=retry,
    )
