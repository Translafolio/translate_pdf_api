"""Bodies about files."""

from uuid import uuid7

from translate_pdf_api.adapters.inbound.http.schemas.file import (
    FileBody,
    FilePageBody,
    StorageUsageBody,
)
from translate_pdf_api.adapters.inbound.http.schemas.run import RunBody
from translate_pdf_api.domain.file import (
    StorageQuota,
    StorageTotals,
    StorageUsage,
    StoredFile,
)

from .....support.factories import NOW, run
from .....support.schemas import SchemaTestCase


class FileBodyTest(SchemaTestCase):
    """A file and a page of files."""

    def test_fields(self) -> None:
        """No content hash ever."""
        self.assert_fields(
            FileBody,
            [
                "id",
                "name",
                "size_bytes",
                "page_count",
                "translated_pages",
                "folder_id",
                "created_at",
                "latest_run",
            ],
            {},
        )
        self.assert_fields(FilePageBody, ["items", "next_cursor"], {})

    def test_from_domain(self) -> None:
        """Every field of the file, which may have no run yet."""
        file = StoredFile(uuid7(), "a.pdf", 10, 2, NOW, uuid7())

        self.assertEqual(
            FileBody.from_domain(file, None, 1).model_dump(),
            {
                "id": file.id,
                "name": "a.pdf",
                "size_bytes": 10,
                "page_count": 2,
                "translated_pages": 1,
                "folder_id": file.folder_id,
                "created_at": NOW,
                "latest_run": None,
            },
        )

    def test_latest_run(self) -> None:
        """The run looks like it does on its own."""
        latest = run()

        body = FileBody.from_domain(StoredFile(uuid7(), "a.pdf", 10, 2, NOW), latest, 0)

        self.assertEqual(body.latest_run, RunBody.from_domain(latest))


class StorageUsageBodyTest(SchemaTestCase):
    """What a user stores."""

    def test_from_domain(self) -> None:
        """Every count, next to its limit."""
        totals = StorageTotals(
            file_count=1,
            page_count=2,
            used_bytes=30,
            translated_bytes=4,
            in_progress_bytes=5,
            edited_bytes=6,
            extracted_bytes=7,
        )

        body = StorageUsageBody.from_domain(
            StorageUsage(totals, StorageQuota(max_bytes=70, max_files=8))
        )

        self.assertEqual(
            body.model_dump(),
            {
                "file_count": 1,
                "max_files": 8,
                "page_count": 2,
                "used_bytes": 30,
                "max_bytes": 70,
                "translated_bytes": 4,
                "in_progress_bytes": 5,
                "edited_bytes": 6,
                "extracted_bytes": 7,
            },
        )
