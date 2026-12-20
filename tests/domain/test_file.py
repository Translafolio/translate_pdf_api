"""Files, names and the storage quota."""

from collections.abc import Iterator
from datetime import datetime
from uuid import UUID

from translate_pdf_api.domain.file import (
    MAX_FILES,
    MAX_NAME_LENGTH,
    Download,
    StorageQuota,
    StoredFile,
    StreamedDownload,
    file_name_problem,
)

from ..support.models import ModelTestCase


class FileModelsTest(ModelTestCase):
    """The shape of the models."""

    def test_stored_file(self) -> None:
        """A file in an account."""
        self.assert_dataclass(
            StoredFile,
            {
                "id": UUID,
                "name": str,
                "size_bytes": int,
                "page_count": int,
                "created_at": datetime,
            },
        )

    def test_storage_quota(self) -> None:
        """The number of files has a default."""
        self.assert_dataclass(
            StorageQuota, {"max_bytes": int, "max_files": int}, {"max_files": 10_000}
        )
        self.assertEqual((MAX_FILES, MAX_NAME_LENGTH), (10_000, 255))

    def test_downloads(self) -> None:
        """A whole PDF, or one in pieces."""
        self.assert_dataclass(Download, {"name": str, "content": bytes})
        self.assert_dataclass(
            StreamedDownload,
            {"name": str, "size_bytes": int, "chunks": Iterator[bytes]},
        )


class StorageQuotaTest(ModelTestCase):
    """Both limits include their last value."""

    def test_has_room(self) -> None:
        """A file may fill the quota exactly, but not exceed it."""
        quota = StorageQuota(max_bytes=100, max_files=2)

        self.assertTrue(quota.has_room(1, 60, 40))
        self.assertFalse(quota.has_room(1, 60, 41))
        self.assertFalse(quota.has_room(2, 0, 1))


class FileNameTest(ModelTestCase):
    """Which names can be used."""

    def test_accepted(self) -> None:
        """Ordinary, international and longest names."""
        for name in ("a.pdf", "a", "漫画 1.pdf", "\u200fשלום.pdf", "👨‍👩‍👧", "a" * 255):
            with self.subTest(name=name):
                self.assertIsNone(file_name_problem(name))

    def test_refused(self) -> None:
        """Each rule has its own explanation."""
        length = "Use 1 to 255 characters"
        characters = "Slashes and control characters are not allowed"
        order = "Characters that reorder the text are not allowed"
        visible = "The name needs a visible character other than dots"
        cases = {
            "": length,
            "a" * 256: length,
            "a/b": characters,
            "a\\b": characters,
            "a\x00b": characters,
            "a\x7fb": characters,
            "a\u202ab": order,
            "a\u202eb": order,
            "a\u2066b": order,
            "a\u2069b": order,
            ".": visible,
            " .. ": visible,
            "\u200b\u200d": visible,
        }
        for name, problem in cases.items():
            with self.subTest(name=name):
                self.assertEqual(file_name_problem(name), problem)
