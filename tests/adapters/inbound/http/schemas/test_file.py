"""Bodies about files."""

from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.file import (
    FileBody,
    FilePageBody,
)
from translate_pdf_api.domain.file import StoredFile

from .....support.factories import NOW
from .....support.schemas import SchemaTestCase


class FileBodyTest(SchemaTestCase):
    """A file and a page of files."""

    def test_fields(self) -> None:
        """No content hash ever."""
        self.assert_fields(
            FileBody, ["id", "name", "size_bytes", "page_count", "created_at"], {}
        )
        self.assert_fields(FilePageBody, ["items", "next_cursor"], {})

    def test_from_domain(self) -> None:
        """Every field of the file."""
        file = StoredFile(uuid7(), "a.pdf", 10, 2, NOW)

        self.assertEqual(
            FileBody.from_domain(file).model_dump(),
            {
                "id": file.id,
                "name": "a.pdf",
                "size_bytes": 10,
                "page_count": 2,
                "created_at": NOW,
            },
        )
