"""Files, names and the storage quota."""

from collections.abc import Iterator
from datetime import datetime
from uuid import UUID, uuid7

from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import (
    MAX_FILES,
    MAX_NAME_LENGTH,
    MAX_THUMBNAIL_BYTES,
    ByteRange,
    Download,
    StorageQuota,
    StorageTotals,
    StorageUsage,
    StoredFile,
    StreamedDownload,
    file_name_problem,
    resolve_range,
)

from ..support.factories import NOW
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
                "folder_id": UUID | None,
            },
            {"folder_id": None},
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
            {
                "name": str,
                "size_bytes": int,
                "chunks": Iterator[bytes],
                "part": ByteRange | None,
            },
            {"part": None},
        )
        self.assert_dataclass(ByteRange, {"start": int, "end": int})

    def test_storage_usage(self) -> None:
        """What is stored, next to its limits."""
        self.assert_dataclass(
            StorageTotals,
            {
                "file_count": int,
                "page_count": int,
                "used_bytes": int,
                "translated_bytes": int,
                "in_progress_bytes": int,
                "edited_bytes": int,
                "extracted_bytes": int,
            },
        )
        self.assert_dataclass(
            StorageUsage, {"totals": StorageTotals, "quota": StorageQuota}
        )

    def test_thumbnail_limit(self) -> None:
        """The largest picture that is kept."""
        self.assertEqual(MAX_THUMBNAIL_BYTES, 4 * 1024 * 1024)


class PagesTest(ModelTestCase):
    """Which pages of a file can be asked for."""

    def test_check_pages(self) -> None:
        """All of them, or some up to the last one."""
        file = StoredFile(uuid7(), "a.pdf", 10, 3, NOW)

        for pages in (None, (3,), (1, 2, 3)):
            with self.subTest(pages=pages):
                file.check_pages(pages)
        with self.assertRaises(ApplicationError) as caught:
            file.check_pages((4, 1))
        self.assertEqual(caught.exception.code, ProblemCode.PAGE_OUT_OF_RANGE)
        self.assertEqual(
            [(error.field, error.message) for error in caught.exception.errors],
            [("pages", "The PDF has 3 pages")],
        )


class StorageQuotaTest(ModelTestCase):
    """Both limits include their last value."""

    def test_has_room(self) -> None:
        """A file may fill the quota exactly, but not exceed it."""
        quota = StorageQuota(max_bytes=100, max_files=2)

        self.assertTrue(quota.has_room(1, 60, 40))
        self.assertFalse(quota.has_room(1, 60, 41))
        self.assertFalse(quota.has_room(2, 0, 1))

    def test_is_full(self) -> None:
        """Full once the last byte is used."""
        quota = StorageQuota(max_bytes=100)

        self.assertEqual(
            [quota.is_full(used) for used in (99, 100, 101)], [False, True, True]
        )


class ByteRangeTest(ModelTestCase):
    """Bytes of a file, from the ends that a client asked for."""

    def test_length(self) -> None:
        """Both ends count."""
        self.assertEqual(ByteRange(0, 0).length, 1)
        self.assertEqual(ByteRange(10, 19).length, 10)

    def test_inside_the_file(self) -> None:
        """An end after the last byte stops there."""
        cases = {
            (0, 0): ByteRange(0, 0),
            (10, 19): ByteRange(10, 19),
            (99, 99): ByteRange(99, 99),
            (0, 99): ByteRange(0, 99),
            (90, 100): ByteRange(90, 99),
            (90, 10**17): ByteRange(90, 99),
            (0, None): ByteRange(0, 99),
            (99, None): ByteRange(99, 99),
        }
        for (first, last), expected in cases.items():
            with self.subTest(first=first, last=last):
                self.assertEqual(resolve_range(first, last, 100), expected)

    def test_last_bytes(self) -> None:
        """More than the file has gives all of it."""
        cases = {
            1: ByteRange(99, 99),
            100: ByteRange(0, 99),
            101: ByteRange(0, 99),
        }
        for last, expected in cases.items():
            with self.subTest(last=last):
                self.assertEqual(resolve_range(None, last, 100), expected)

    def test_no_byte_asked_for(self) -> None:
        """Past the end, backwards, empty, or in an empty file."""
        cases = (
            (100, None, 100),
            (100, 200, 100),
            (5, 4, 100),
            (None, 0, 100),
            (None, None, 100),
            (0, None, 0),
            (0, 0, 0),
            (None, 1, 0),
        )
        for first, last, size in cases:
            with self.subTest(first=first, last=last, size=size):
                self.assertIsNone(resolve_range(first, last, size))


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
