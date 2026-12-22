"""Uploads, downloads and deletion of files."""

import asyncio
import unittest
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid7

from translate_pdf_api.application.files import Files
from translate_pdf_api.application.ports import FileStore, PdfInspector
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.file import (
    ByteRange,
    StorageQuota,
    StorageTotals,
    StorageUsage,
    StoredFile,
    StreamedDownload,
)
from translate_pdf_api.domain.file_filter import FileFilter, FileRunState

from ..support.factories import NOW


class FilesTest(unittest.IsolatedAsyncioTestCase):
    """Every call is for one user."""

    def setUp(self) -> None:
        """Replace the store and the inspector."""
        self.store = Mock(spec=FileStore)
        self.inspector = Mock(spec=PdfInspector)
        self.quota = StorageQuota(100)
        self.files = Files(self.store, self.inspector, self.quota)
        self.user_id = uuid7()

    async def test_upload_checks_the_pdf_first(self) -> None:
        """The page count of the check is stored, within the quota."""
        self.inspector.count_pages.return_value = 7
        path = Path("a.pdf")

        result = await self.files.upload(self.user_id, "name", path)

        self.assertIs(result, self.store.add_file.return_value)
        self.inspector.count_pages.assert_awaited_once_with(path)
        self.store.add_file.assert_called_once_with(
            self.user_id, "name", path, 7, self.quota
        )

    async def test_refused_pdf_is_not_stored(self) -> None:
        """The inspector's answer is passed on."""
        self.inspector.count_pages.side_effect = ApplicationError(
            ProblemCode.INVALID_PDF, "Bad"
        )

        with self.assertRaises(ApplicationError):
            await self.files.upload(self.user_id, "name", Path("a.pdf"))

        self.store.add_file.assert_not_called()

    async def test_reads_and_deletes(self) -> None:
        """All pass the user on to the store."""
        file_id, cursor = uuid7(), uuid7()

        self.assertIs(
            self.files.list_files(self.user_id, 3, cursor),
            self.store.list_files.return_value,
        )
        self.assertIs(
            self.files.get(self.user_id, file_id), self.store.get_file.return_value
        )
        self.assertIs(
            self.files.download(self.user_id, file_id),
            self.store.stream_content.return_value,
        )
        self.files.delete(self.user_id, file_id)

        self.store.list_files.assert_called_once_with(
            self.user_id, 3, cursor, FileFilter()
        )
        self.store.get_file.assert_called_once_with(self.user_id, file_id)
        self.store.stream_content.assert_called_once_with(self.user_id, file_id)
        self.store.delete_file.assert_called_once_with(self.user_id, file_id)

    async def test_list_with_a_filter(self) -> None:
        """The store decides which files match."""
        wanted = FileFilter("vol", frozenset({FileRunState.FAILED}))

        self.files.list_files(self.user_id, 3, None, wanted)

        self.store.list_files.assert_called_once_with(self.user_id, 3, None, wanted)

    async def test_usage(self) -> None:
        """The totals of the user, next to the quota."""
        totals = StorageTotals(2, 7, 65, 30, 20, 10, 5)
        self.store.storage_totals.return_value = totals

        self.assertEqual(
            self.files.usage(self.user_id), StorageUsage(totals, self.quota)
        )
        self.store.storage_totals.assert_called_once_with(self.user_id)

    async def test_download_of_a_range(self) -> None:
        """The ends are fitted to the PDF; without a byte in it, all is sent."""
        file_id = uuid7()
        self.store.get_file.return_value = StoredFile(file_id, "a.pdf", 100, 1, NOW)
        cases = (
            ((10, 19), ByteRange(10, 19)),
            ((90, None), ByteRange(90, 99)),
            ((None, 5), ByteRange(95, 99)),
            ((100, None), None),
        )
        for requested, part in cases:
            with self.subTest(requested=requested):
                self.assertIs(
                    self.files.download(self.user_id, file_id, requested),
                    self.store.stream_content.return_value,
                )
                self.store.get_file.assert_called_with(self.user_id, file_id)
                self.store.stream_content.assert_called_with(
                    self.user_id, file_id, part
                )


class ThumbnailTest(unittest.IsolatedAsyncioTestCase):
    """A picture is drawn once and kept."""

    def setUp(self) -> None:
        """A stored PDF in two pieces, without a picture."""
        self.store = Mock(spec=FileStore)
        self.store.get_thumbnail.return_value = None
        self.store.stream_content.side_effect = lambda user_id, file_id: (
            StreamedDownload("a.pdf", 8, iter((b"%PDF", b"-1.7")))
        )
        self.inspector = Mock(spec=PdfInspector)
        self.inspector.draw_thumbnail.return_value = b"jpeg"
        self.files = Files(self.store, self.inspector, StorageQuota(100))
        self.user_id, self.file_id = uuid7(), uuid7()

    async def test_kept_picture(self) -> None:
        """The PDF is not even read."""
        self.store.get_thumbnail.return_value = b"kept"

        image = await self.files.thumbnail(self.user_id, self.file_id)

        self.assertEqual(image, b"kept")
        self.store.get_thumbnail.assert_called_once_with(self.user_id, self.file_id)
        self.store.stream_content.assert_not_called()
        self.inspector.draw_thumbnail.assert_not_called()

    async def test_draws_and_keeps(self) -> None:
        """The whole PDF is drawn from a copy, which is removed again."""
        seen: list[tuple[Path, bytes]] = []

        async def draw(content: Path) -> bytes:
            seen.append((content, content.read_bytes()))
            return b"jpeg"

        self.inspector.draw_thumbnail.side_effect = draw

        image = await self.files.thumbnail(self.user_id, self.file_id)

        self.assertEqual(image, b"jpeg")
        [(path, content)] = seen
        self.assertEqual(content, b"%PDF-1.7")
        self.assertFalse(path.parent.exists())
        self.store.stream_content.assert_called_once_with(self.user_id, self.file_id)
        self.store.save_thumbnail.assert_called_once_with(
            self.user_id, self.file_id, b"jpeg"
        )

    async def test_drawn_by_another_request(self) -> None:
        """A picture that appeared while waiting is not drawn again."""
        self.store.get_thumbnail.side_effect = [None, b"theirs"]

        image = await self.files.thumbnail(self.user_id, self.file_id)

        self.assertEqual(image, b"theirs")
        self.inspector.draw_thumbnail.assert_not_called()
        self.store.save_thumbnail.assert_not_called()

    async def test_page_that_cannot_be_drawn(self) -> None:
        """There is no picture to find, and the store keeps that it failed."""
        self.inspector.draw_thumbnail.return_value = None

        with self.assertRaises(ApplicationError) as caught:
            await self.files.thumbnail(self.user_id, self.file_id)

        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        self.store.save_thumbnail.assert_called_once_with(
            self.user_id, self.file_id, None
        )

    async def test_file_of_another_user(self) -> None:
        """The store's answer is passed on before anything is read."""
        self.store.get_thumbnail.side_effect = ApplicationError(
            ProblemCode.NOT_FOUND, "Not found"
        )

        with self.assertRaises(ApplicationError):
            await self.files.thumbnail(self.user_id, self.file_id)

        self.store.stream_content.assert_not_called()

    async def test_two_at_a_time(self) -> None:
        """More requests wait, as each drawing reads a whole PDF."""
        drawing = 0
        most = 0
        two, go_on = asyncio.Event(), asyncio.Event()

        async def draw(_content: Path) -> bytes:
            nonlocal drawing, most
            drawing += 1
            most = max(most, drawing)
            if drawing == 2:
                two.set()
            await go_on.wait()
            drawing -= 1
            return b"jpeg"

        self.inspector.draw_thumbnail.side_effect = draw

        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(self.files.thumbnail(uuid7(), uuid7()))
                for _ in range(5)
            ]
            await two.wait()
            # Time for a third one to start, if it could.
            await asyncio.sleep(0.05)
            go_on.set()

        self.assertEqual([task.result() for task in tasks], [b"jpeg"] * 5)
        self.assertEqual(most, 2)

    async def test_one_user_takes_one_slot(self) -> None:
        """However many a user asks for, someone else still gets theirs."""
        slow = [uuid7() for _ in range(3)]
        drawing = 0
        most = 0
        started, go_on = asyncio.Event(), asyncio.Event()

        def stream(user_id: UUID, _file_id: UUID) -> StreamedDownload:
            content = b"slow" if user_id == self.user_id else b"fast"
            return StreamedDownload("a.pdf", 4, iter((content,)))

        async def draw(content: Path) -> bytes:
            nonlocal drawing, most
            if content.read_bytes() == b"fast":
                return b"fast"
            drawing += 1
            most = max(most, drawing)
            started.set()
            await go_on.wait()
            drawing -= 1
            return b"slow"

        self.store.stream_content.side_effect = stream
        self.inspector.draw_thumbnail.side_effect = draw

        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(self.files.thumbnail(self.user_id, file_id))
                for file_id in slow
            ]
            await started.wait()
            self.assertEqual(await self.files.thumbnail(uuid7(), uuid7()), b"fast")
            go_on.set()

        self.assertEqual([task.result() for task in tasks], [b"slow"] * 3)
        self.assertEqual(most, 1)
