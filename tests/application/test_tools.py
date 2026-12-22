"""Tools on stored and on sent files."""

import asyncio
import io
import threading
import unittest
from collections.abc import Iterator, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO
from unittest.mock import Mock
from uuid import UUID, uuid7

from translate_pdf_api.application.ports import FileStore, PdfTools
from translate_pdf_api.application.tools import Tools
from translate_pdf_api.domain.errors import (
    ApplicationError,
    FieldError,
    ProblemCode,
    not_found,
)
from translate_pdf_api.domain.file import StreamedDownload
from translate_pdf_api.domain.tools import MergePdfs, PdfTool, ToolRequest


class ToolsTest(unittest.IsolatedAsyncioTestCase):
    """A tool that joins the bytes of its sources."""

    def setUp(self) -> None:
        """Two stored files in pieces, and two sent ones."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.uploads = [Path(directory.name) / name for name in ("0.pdf", "1.pdf")]
        for path in self.uploads:
            path.write_bytes(b"sent " + path.stem.encode() + b";")
        self.contents = {uuid7(): (b"stored", b" a;"), uuid7(): (b"stored b;",)}
        self.store = Mock(spec=FileStore)
        self.store.stream_content.side_effect = self._stream
        self.adapter = Mock(spec=PdfTools)
        self.adapter.run.side_effect = self._join
        self.tools = Tools(self.store, self.adapter)
        self.user_id = uuid7()
        self.sources: list[Path] = []
        self.result = io.BytesIO()

    def _stream(self, user_id: UUID, file_id: UUID) -> StreamedDownload:
        self.assertEqual(user_id, self.user_id)
        if file_id not in self.contents:
            raise not_found()
        return StreamedDownload("private name.pdf", 9, iter(self.contents[file_id]))

    async def _join(
        self, tool: PdfTool, sources: Sequence[Path], result: IO[bytes]
    ) -> None:
        self.assertEqual(tool, MergePdfs())
        self.sources = list(sources)
        for source in sources:
            result.write(source.read_bytes())

    async def _run(
        self, inputs: tuple[UUID | None, ...], uploads: Sequence[Path] = ()
    ) -> None:
        request = ToolRequest(MergePdfs(), inputs)
        await self.tools.run(self.user_id, request, uploads, self.result)

    async def test_inputs_in_order(self) -> None:
        """Each null takes the next sent file. A stored one is copied once."""
        first, second = self.contents

        await self._run((second, None, first, None, second), self.uploads)

        self.assertEqual(
            self.result.getvalue(), b"stored b;sent 0;stored a;sent 1;stored b;"
        )
        self.assertEqual(self.store.stream_content.call_count, 2)
        for copy in (self.sources[0], self.sources[2]):
            self.assertEqual(copy.suffix, ".pdf")
            self.assertNotIn("private", str(copy))
            self.assertFalse(copy.parent.exists())

    async def test_count_of_sent_files(self) -> None:
        """Neither too few nor too many, whatever is stored."""
        file_id = next(iter(self.contents))
        for inputs, uploads, message in (
            ((None, None), self.uploads[:1], "These options need 2, not 1"),
            ((None, file_id), self.uploads, "These options need 1, not 2"),
            ((file_id, file_id), self.uploads[:1], "These options need 0, not 1"),
        ):
            with (
                self.subTest(message=message),
                self.assertRaises(ApplicationError) as caught,
            ):
                await self._run(inputs, uploads)
            self.assertEqual(caught.exception.code, ProblemCode.INVALID_REQUEST)
            self.assertEqual(caught.exception.errors, (FieldError("files", message),))
        self.store.stream_content.assert_not_called()
        self.adapter.run.assert_not_called()

    async def test_file_of_another_user(self) -> None:
        """The store does not find it, and nothing starts."""
        with self.assertRaises(ApplicationError) as caught:
            await self._run((next(iter(self.contents)), uuid7()))

        self.assertEqual(caught.exception.code, ProblemCode.NOT_FOUND)
        self.adapter.run.assert_not_called()

    async def test_refused(self) -> None:
        """The tool's answer is passed on, and its slot is free again."""
        self.adapter.run.side_effect = ApplicationError(ProblemCode.INVALID_PDF, "Bad")

        for _ in range(3):
            with self.assertRaises(ApplicationError) as caught:
                async with asyncio.timeout(10):
                    await self._run((None,), self.uploads[:1])
            self.assertEqual(caught.exception.code, ProblemCode.INVALID_PDF)

    async def test_canceled_copy(self) -> None:
        """No thread goes on reading once the request has ended."""
        reading, go_on = threading.Event(), threading.Event()
        read: list[int] = []

        def chunks() -> Iterator[bytes]:
            for number in range(100):
                reading.set()
                go_on.wait(10)
                read.append(number)
                yield b"a"

        self.store.stream_content.side_effect = lambda user_id, file_id: (
            StreamedDownload("a.pdf", 100, chunks())
        )
        work = asyncio.create_task(self._run((uuid7(),)))
        await asyncio.to_thread(reading.wait, 10)

        work.cancel()
        await asyncio.wait({work}, timeout=10)
        go_on.set()
        await asyncio.get_running_loop().shutdown_default_executor()

        self.assertTrue(work.cancelled())
        self.assertEqual(read, [0])
        self.adapter.run.assert_not_called()

    async def test_two_at_a_time(self) -> None:
        """More requests wait, as each tool uses much memory. A user has one of them."""
        working = 0
        most = 0
        two, go_on = asyncio.Event(), asyncio.Event()

        async def work(*_: object) -> None:
            nonlocal working, most
            working += 1
            most = max(most, working)
            if working == 2:
                two.set()
            await go_on.wait()
            working -= 1

        self.adapter.run.side_effect = work

        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            for user_id in (self.user_id, self.user_id, self.user_id, uuid7(), uuid7()):
                request = ToolRequest(MergePdfs(), (None,))
                group.create_task(
                    self.tools.run(user_id, request, self.uploads[:1], self.result)
                )
            await two.wait()
            # Time for a third one to start, if it could.
            await asyncio.sleep(0.05)
            go_on.set()

        self.assertEqual(self.adapter.run.await_count, 5)
        self.assertEqual(most, 2)

    async def test_one_for_each_user(self) -> None:
        """Someone who sends many still leaves room for the others."""
        other = uuid7()
        request = ToolRequest(MergePdfs(), (None,))
        started, go_on = asyncio.Event(), asyncio.Event()

        async def work(*_: object) -> None:
            started.set()
            await go_on.wait()

        self.adapter.run.side_effect = work

        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            for _ in range(3):
                group.create_task(self._run((None,), self.uploads[:1]))
            await started.wait()
            # Time for a second one of the same user to start, if it could.
            await asyncio.sleep(0.05)
            self.assertEqual(self.adapter.run.await_count, 1)
            started.clear()
            group.create_task(
                self.tools.run(other, request, self.uploads[:1], self.result)
            )
            await started.wait()
            self.assertEqual(self.adapter.run.await_count, 2)
            go_on.set()

        self.assertEqual(self.adapter.run.await_count, 4)
