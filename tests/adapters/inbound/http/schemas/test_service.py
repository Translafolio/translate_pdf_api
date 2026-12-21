"""The body of the health check."""

from translate_pdf_api.adapters.inbound.http.schemas.service import HealthBody

from .....support.schemas import SchemaTestCase


class HealthBodyTest(SchemaTestCase):
    """Only one status exists."""

    def test_status(self) -> None:
        """It says ok, or nothing."""
        self.assert_fields(HealthBody, ["status"], {})
        self.assert_accepts(HealthBody, {}, "status", "ok")
        self.assert_refuses(HealthBody, {}, "status", "down", None)
