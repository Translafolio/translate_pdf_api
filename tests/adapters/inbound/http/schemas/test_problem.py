"""The body of errors."""

from translate_pdf_api.adapters.inbound.http.schemas.problem import (
    FieldErrorBody,
    ProblemBody,
)
from translate_pdf_api.domain.errors import ProblemCode

from .....support.schemas import SchemaTestCase


class ProblemBodyTest(SchemaTestCase):
    """RFC 9457 with a code and field errors."""

    def test_fields(self) -> None:
        """All are always present."""
        self.assert_fields(FieldErrorBody, ["field", "message"], {})
        self.assert_fields(ProblemBody, ["title", "status", "code", "errors"], {})
        self.assertIs(ProblemBody.model_fields["code"].annotation, ProblemCode)
