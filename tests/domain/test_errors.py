"""Error codes and errors of the contract."""

from translate_pdf_api.domain.errors import (
    ApplicationError,
    FieldError,
    ProblemCode,
    not_found,
)

from ..support.models import ModelTestCase


class ErrorsTest(ModelTestCase):
    """Clients depend on every code."""

    def test_problem_codes(self) -> None:
        """A code is added or renamed on purpose only."""
        self.assertEqual(
            [code.value for code in ProblemCode],
            [
                "unauthenticated",
                "invalid_login",
                "invalid_reset_link",
                "too_many_attempts",
                "signup_disabled",
                "username_taken",
                "email_taken",
                "not_found",
                "invalid_request",
                "credential_name_taken",
                "credential_in_use",
                "api_key_required",
                "endpoint_not_allowed",
                "unknown_credential",
                "llm_settings_required",
                "file_too_large",
                "request_too_large",
                "storage_full",
                "unsupported_media_type",
                "invalid_pdf",
                "invalid_image",
                "folder_name_taken",
                "too_many_folders",
                "unknown_language",
                "page_out_of_range",
                "run_active",
                "run_finished",
                "too_many_active_runs",
                "too_many_streams",
                "result_not_ready",
                "result_unavailable",
                "unavailable",
                "internal_error",
            ],
        )

    def test_field_error(self) -> None:
        """A field error names the field and the problem."""
        self.assert_dataclass(FieldError, {"field": str, "message": str})

    def test_application_error(self) -> None:
        """The title is the message, and the extras are optional."""
        error = ApplicationError(ProblemCode.UNAVAILABLE, "Later")

        self.assertEqual(str(error), "Later")
        self.assertEqual(error.code, ProblemCode.UNAVAILABLE)
        self.assertEqual(error.title, "Later")
        self.assertEqual(error.errors, ())
        self.assertIsNone(error.retry_after_seconds)

    def test_application_error_with_details(self) -> None:
        """Field errors and the time to wait are kept."""
        errors = (FieldError("a", "b"),)

        error = ApplicationError(
            ProblemCode.UNAVAILABLE, "Later", errors=errors, retry_after_seconds=3
        )

        self.assertEqual((error.errors, error.retry_after_seconds), (errors, 3))

    def test_not_found(self) -> None:
        """One answer for what is missing and what belongs to others."""
        error = not_found()

        self.assertEqual((error.code, error.title), (ProblemCode.NOT_FOUND, "Not found"))
