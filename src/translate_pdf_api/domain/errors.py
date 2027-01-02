"""Errors that are part of the API contract."""

from dataclasses import dataclass
from enum import StrEnum


class ProblemCode(StrEnum):
    """Machine-readable reason of a refused request."""

    UNAUTHENTICATED = "unauthenticated"
    INVALID_LOGIN = "invalid_login"
    INVALID_RESET_LINK = "invalid_reset_link"
    TOO_MANY_ATTEMPTS = "too_many_attempts"
    SIGNUP_DISABLED = "signup_disabled"
    USERNAME_TAKEN = "username_taken"
    EMAIL_TAKEN = "email_taken"
    NOT_FOUND = "not_found"
    INVALID_REQUEST = "invalid_request"
    CREDENTIAL_NAME_TAKEN = "credential_name_taken"
    CREDENTIAL_IN_USE = "credential_in_use"
    API_KEY_REQUIRED = "api_key_required"
    ENDPOINT_NOT_ALLOWED = "endpoint_not_allowed"
    UNKNOWN_CREDENTIAL = "unknown_credential"
    LLM_SETTINGS_REQUIRED = "llm_settings_required"
    FILE_TOO_LARGE = "file_too_large"
    REQUEST_TOO_LARGE = "request_too_large"
    STORAGE_FULL = "storage_full"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    INVALID_PDF = "invalid_pdf"
    INVALID_IMAGE = "invalid_image"
    FOLDER_NAME_TAKEN = "folder_name_taken"
    TOO_MANY_FOLDERS = "too_many_folders"
    UNKNOWN_LANGUAGE = "unknown_language"
    PAGE_OUT_OF_RANGE = "page_out_of_range"
    RUN_ACTIVE = "run_active"
    RUN_FINISHED = "run_finished"
    TOO_MANY_ACTIVE_RUNS = "too_many_active_runs"
    TOO_MANY_STREAMS = "too_many_streams"
    RESULT_NOT_READY = "result_not_ready"
    RESULT_UNAVAILABLE = "result_unavailable"
    UNAVAILABLE = "unavailable"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True)
class FieldError:
    """One invalid field and what is wrong with it."""

    field: str
    message: str


class ApplicationError(Exception):
    """A request that can't be fulfilled, with a message that is safe to show."""

    def __init__(
        self,
        code: ProblemCode,
        title: str,
        *,
        errors: tuple[FieldError, ...] = (),
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(title)
        self.code = code
        self.title = title
        self.errors = errors
        self.retry_after_seconds = retry_after_seconds


def not_found() -> ApplicationError:
    """Build the one answer for missing resources and those of other users."""
    return ApplicationError(ProblemCode.NOT_FOUND, "Not found")
