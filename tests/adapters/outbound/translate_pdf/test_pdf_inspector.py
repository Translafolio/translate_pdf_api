"""Uploads are checked in a child process."""

import asyncio
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.translate_pdf import pdf_inspector
from translate_pdf_api.adapters.outbound.translate_pdf.pdf_inspector import (
    ProcessPdfInspector,
)
from translate_pdf_api.application.ports import PdfInspector
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode

from ....support.models import ModelTestCase
from ....support.pdfs import write_pdf

_PATH = {"PATH": os.environ["PATH"]}


@contextmanager
def _child(script: str) -> Iterator[list[asyncio.subprocess.Process]]:
    """Start a script instead of the checking module."""
    start = asyncio.create_subprocess_exec
    started: list[asyncio.subprocess.Process] = []

    async def replaced(
        *_: str,
        stdin: int,
        stdout: int,
        stderr: int | None = None,
        env: Mapping[str, str],
        cwd: str,
        start_new_session: bool = False,
    ) -> asyncio.subprocess.Process:
        process = await start(
            sys.executable,
            "-c",
            script,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            env=env,
            cwd=cwd,
            start_new_session=start_new_session,
        )
        started.append(process)
        return process

    with patch.object(asyncio, "create_subprocess_exec", replaced):
        yield started


class ProcessPdfInspectorTest(unittest.IsolatedAsyncioTestCase):
    """The real child process, and ones that misbehave."""

    def setUp(self) -> None:
        """A directory for the PDFs."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "file.pdf"
        self.inspector = ProcessPdfInspector(_PATH)

    async def _refusal(self) -> str:
        with self.assertRaises(ApplicationError) as caught:
            await self.inspector.count_pages(self.path)
        self.assertEqual(caught.exception.code, ProblemCode.INVALID_PDF)
        return caught.exception.title

    async def test_counts_pages(self) -> None:
        """With the real checks."""
        write_pdf(self.path, pages=4)

        self.assertEqual(await self.inspector.count_pages(self.path), 4)

    async def test_refuses_javascript(self) -> None:
        """With the real checks."""
        write_pdf(self.path, script="app.alert(1)")

        self.assertEqual(
            await self._refusal(), "PDFs with JavaScript are not accepted"
        )

    async def test_crash(self) -> None:
        """A process that dies says nothing."""
        with _child("raise SystemExit(3)"), self.assertLogs(
            pdf_inspector.logger, "WARNING"
        ):
            self.assertEqual(
                await self._refusal(), "The PDF could not be read safely"
            )

    async def test_too_slow(self) -> None:
        """It is killed."""
        with (
            _child("import time; time.sleep(60)") as started,
            patch.object(pdf_inspector, "_TIMEOUT_SECONDS", 0.2),
        ):
            self.assertEqual(await self._refusal(), "The PDF takes too long to read")

        self.assertIsNotNone(started[0].returncode)

    async def test_problem_without_a_message(self) -> None:
        """A general answer."""
        script = 'print(\'{"page_count": null, "problem": null}\')'

        with _child(script):
            self.assertEqual(await self._refusal(), "The PDF is invalid")

    async def test_environment(self) -> None:
        """Only the given variables, so no secret."""
        script = (
            "import json, os; print(json.dumps({'page_count': "
            "len(set(os.environ) - {'PATH', 'LC_CTYPE'}), 'problem': None}))"
        )

        with _child(script):
            self.assertEqual(await self.inspector.count_pages(self.path), 0)


class DrawThumbnailTest(unittest.IsolatedAsyncioTestCase):
    """The real drawing process, and ones that misbehave."""

    def setUp(self) -> None:
        """A directory for the PDFs."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "file.pdf"
        self.inspector = ProcessPdfInspector(_PATH)

    async def _assert_nothing(self, warning: str) -> None:
        """Check that there is no picture, and that the log says why."""
        with self.assertLogs(pdf_inspector.logger, "WARNING") as logs:
            self.assertIsNone(await self.inspector.draw_thumbnail(self.path))
        self.assertEqual([record.getMessage() for record in logs.records], [warning])

    async def test_first_page(self) -> None:
        """A complete JPEG from the real process."""
        write_pdf(self.path, pages=2)

        image = await self.inspector.draw_thumbnail(self.path)

        if image is None:
            self.fail("No picture")
        self.assertTrue(image.startswith(b"\xff\xd8\xff"))
        self.assertTrue(image.endswith(b"\xff\xd9"))

    async def test_unusable_pdf(self) -> None:
        """The real process gives up."""
        self.path.write_bytes(b"not a PDF")

        await self._assert_nothing("Thumbnail failed exit_code: 1")

    async def test_crash(self) -> None:
        """Whatever it wrote before is not used."""
        with _child("print('partial', flush=True); raise SystemExit(3)"):
            await self._assert_nothing("Thumbnail failed exit_code: 3")

    async def test_size(self) -> None:
        """Some bytes, and no more than are kept."""
        for size, is_drawn in ((0, False), (1, True), (10, True), (11, False)):
            with (
                self.subTest(size=size),
                _child(f"print('a' * {size}, end='')"),
                patch.object(pdf_inspector, "MAX_THUMBNAIL_BYTES", 10),
            ):
                if is_drawn:
                    image = await self.inspector.draw_thumbnail(self.path)
                    self.assertEqual(image, b"a" * size)
                else:
                    await self._assert_nothing("Thumbnail failed exit_code: 0")

    async def test_too_slow(self) -> None:
        """It is killed."""
        with (
            _child("import time; time.sleep(60)") as started,
            patch.object(pdf_inspector, "_TIMEOUT_SECONDS", 0.2),
        ):
            await self._assert_nothing("Thumbnail took too long")

        self.assertIsNotNone(started[0].returncode)

    async def test_environment(self) -> None:
        """Only the given variables, so no secret."""
        script = (
            "import os; print(sorted(set(os.environ) - {'PATH', 'LC_CTYPE'}), end='')"
        )

        with _child(script):
            self.assertEqual(await self.inspector.draw_thumbnail(self.path), b"[]")


class PdfInspectorPortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(ProcessPdfInspector, PdfInspector)
