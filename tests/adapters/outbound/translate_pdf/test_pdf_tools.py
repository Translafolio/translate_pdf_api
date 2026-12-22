"""Tools run in a child process."""

import asyncio
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from translate_pdf_api.adapters.outbound.translate_pdf import pdf_tools
from translate_pdf_api.adapters.outbound.translate_pdf.pdf_tools import ProcessPdfTools
from translate_pdf_api.application.ports import PdfTools
from translate_pdf_api.domain.errors import ApplicationError, ProblemCode
from translate_pdf_api.domain.tools import (
    ArrangePdf,
    Compression,
    CompressPdf,
    ImagesToPdf,
    MergePdfs,
    PageMargin,
    PageOrientation,
    PageRange,
    PageSize,
    PdfTool,
    RotatePdf,
    SplitPdf,
)

from ....support.models import ModelTestCase
from ....support.pdfs import read_pages, write_numbered_pdf, write_pdf
from ....support.pictures import png

_IMAGE = ImagesToPdf(PageSize.A4, PageOrientation.LANDSCAPE, PageMargin.SMALL, (0,))
_ROTATE = RotatePdf(1, None)
# The real process, with a limit that a small PDF can reach.
_TINY_LIMIT = """
import resource
from translate_pdf_api.adapters.outbound.translate_pdf import tool_process
tool_process._LIMITS = ((resource.RLIMIT_FSIZE, 500),)
tool_process.main()
"""


@contextmanager
def _child(script: str) -> Iterator[list[asyncio.subprocess.Process]]:
    """Start a script instead of the tool's module."""
    start = asyncio.create_subprocess_exec
    started: list[asyncio.subprocess.Process] = []

    async def replaced(
        *_: str,
        stdin: int,
        stdout: int,
        stderr: int,
        env: Mapping[str, str],
        cwd: str,
        pass_fds: Sequence[int],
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
            pass_fds=pass_fds,
        )
        started.append(process)
        return process

    with patch.object(asyncio, "create_subprocess_exec", replaced):
        yield started


class ProcessTestCase(unittest.IsolatedAsyncioTestCase):
    """A directory with a PDF of three numbered pages."""

    def setUp(self) -> None:
        """Keep temporary files where they can be counted."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.temporary = self.directory / "temporary"
        self.temporary.mkdir()
        place = patch.object(tempfile, "tempdir", str(self.temporary))
        place.start()
        self.addCleanup(place.stop)
        self.pdf = write_numbered_pdf(self.directory / "0.pdf", 3)
        self.made = self.directory / "made"
        self.tools = ProcessPdfTools({"PATH": os.environ["PATH"]})

    async def _run(self, tool: PdfTool, *sources: Path) -> None:
        with self.made.open("wb") as result:
            await self.tools.run(tool, sources, result)
        self._assert_nothing_left()

    def _assert_nothing_left(self) -> None:
        self.assertEqual(list(self.temporary.iterdir()), [])

    async def _refusal(self, tool: PdfTool, *sources: Path) -> tuple[str, str]:
        with self.assertRaises(ApplicationError) as caught:
            await self._run(tool, *sources)
        self._assert_nothing_left()
        return caught.exception.code.value, caught.exception.title


class RealProcessTest(ProcessTestCase):
    """The real tools."""

    async def test_merge(self) -> None:
        """In order, and the same PDF may come again."""
        other = write_numbered_pdf(self.directory / "1.pdf", 1)

        await self._run(MergePdfs(), self.pdf, other, self.pdf)

        self.assertEqual(
            [text for text, _ in read_pages(self.made)], list("123" "1" "123")
        )

    async def test_split(self) -> None:
        """A ZIP file whose names keep the order of the ranges."""
        await self._run(
            SplitPdf((PageRange(2, 3), PageRange(1, 1), PageRange(1, 1))), self.pdf
        )

        with ZipFile(self.made) as archive:
            names = archive.namelist()
            archive.extractall(self.directory)
        self.assertEqual(
            names, ["001_pages-2-3.pdf", "002_pages-1-1.pdf", "003_pages-1-1.pdf"]
        )
        self.assertEqual(
            [[text for text, _ in read_pages(self.directory / name)] for name in names],
            [["2", "3"], ["1"], ["1"]],
        )

    async def test_compress(self) -> None:
        """Never larger, and with every page."""
        for level in Compression:
            with self.subTest(level=level):
                await self._run(CompressPdf(level), self.pdf)
                self.assertLessEqual(
                    self.made.stat().st_size, self.pdf.stat().st_size
                )
                self.assertEqual(len(read_pages(self.made)), 3)

    async def test_rotate(self) -> None:
        """All pages or chosen ones."""
        for pages, expected in ((None, [270, 270, 270]), ((3, 1), [270, 0, 270])):
            with self.subTest(pages=pages):
                await self._run(RotatePdf(3, pages), self.pdf)
                self.assertEqual(
                    [rotation for _, rotation in read_pages(self.made)], expected
                )

    async def test_arrange(self) -> None:
        """Exactly these pages."""
        await self._run(ArrangePdf((3, 1)), self.pdf)

        self.assertEqual([text for text, _ in read_pages(self.made)], ["3", "1"])

    async def test_images(self) -> None:
        """A page for each picture."""
        pictures = [self.directory / f"picture-{number}" for number in range(2)]
        for picture in pictures:
            picture.write_bytes(png(20, 10))

        await self._run(
            ImagesToPdf(PageSize.A4, PageOrientation.PORTRAIT, PageMargin.NONE, (0, 1)),
            *pictures,
        )

        self.assertEqual(len(read_pages(self.made)), 2)

    async def test_hostile_pdfs(self) -> None:
        """Refused like an upload, before any tool, wherever they are."""
        whole = self.pdf.read_bytes()
        empty, text, cut, script, locked = (
            self.directory / f"bad-{number}.pdf" for number in range(5)
        )
        empty.write_bytes(b"")
        text.write_bytes(b"secret, not a PDF")
        cut.write_bytes(whole[: len(whole) // 2])
        write_pdf(script, script="app.alert(1)")
        write_numbered_pdf(locked, 1, locked=True)
        for name, path in {
            "empty": empty,
            "text": text,
            "truncated": cut,
            "JavaScript": script,
            "encrypted": locked,
        }.items():
            with self.subTest(name=name):
                code, title = await self._refusal(MergePdfs(), self.pdf, path)
                self.assertEqual(code, "invalid_pdf")
                self.assertNotIn("secret", title)
                self.assertNotIn("safely", title)

    async def test_hostile_pictures(self) -> None:
        """Only the header of a huge picture is read."""
        whole = png(100, 100)
        for name, content in {
            "empty": b"",
            "a PDF": self.pdf.read_bytes(),
            "truncated": whole[: len(whole) // 2],
            "huge": png(60_000, 60_000, stored_rows=1),
        }.items():
            with self.subTest(name=name):
                picture = self.directory / "picture"
                picture.write_bytes(content)
                code, title = await self._refusal(_IMAGE, picture)
                self.assertEqual(code, "invalid_image")
                self.assertNotIn("processed", title)

    async def test_missing_page(self) -> None:
        """A page past the end."""
        for tool in (
            ArrangePdf((4,)),
            RotatePdf(1, (4,)),
            SplitPdf((PageRange(1, 1), PageRange(3, 4))),
        ):
            with self.subTest(tool=tool):
                code, _ = await self._refusal(tool, self.pdf)
                self.assertEqual(code, "page_out_of_range")

    async def test_too_large(self) -> None:
        """The real process notices its limit, also within the PDF library."""
        for tool in (_ROTATE, SplitPdf((PageRange(1, 3),))):
            with self.subTest(tool=tool), _child(_TINY_LIMIT):
                self.assertEqual(
                    await self._refusal(tool, self.pdf),
                    ("file_too_large", "The new file would be larger than 200 MiB"),
                )


class MisbehavingProcessTest(ProcessTestCase):
    """Processes that don't do what they should."""

    async def test_crash(self) -> None:
        """The code says which kind of file it was."""
        for tool, code in ((_ROTATE, "invalid_pdf"), (_IMAGE, "invalid_image")):
            with (
                self.subTest(code=code),
                _child("print('secret'); raise SystemExit(3)"),
                self.assertLogs(pdf_tools.logger, "WARNING") as logs,
            ):
                self.assertEqual(
                    await self._refusal(tool, self.pdf),
                    (code, "The files could not be processed safely"),
                )
            self.assertEqual(
                [record.getMessage() for record in logs.records],
                ["PDF tool failed exit_code: 3"],
            )

    async def test_too_slow(self) -> None:
        """It is killed."""
        with (
            _child("import time; time.sleep(60)") as started,
            patch.object(pdf_tools, "_TIMEOUT_SECONDS", 0.2),
            self.assertLogs(pdf_tools.logger, "WARNING"),
        ):
            self.assertEqual(
                await self._refusal(_ROTATE, self.pdf),
                ("invalid_pdf", "The files take too long to process"),
            )

        self.assertIsNotNone(started[0].returncode)

    async def test_canceled(self) -> None:
        """It is killed as well, and its files are removed."""
        with _child("import time; time.sleep(60)") as started:
            work = asyncio.create_task(self._run(_ROTATE, self.pdf))
            async with asyncio.timeout(10):
                while not started:
                    await asyncio.sleep(0.01)
            work.cancel()
            await asyncio.wait({work}, timeout=10)

        self.assertTrue(work.cancelled())
        self.assertIsNotNone(started[0].returncode)
        self._assert_nothing_left()

    async def test_environment(self) -> None:
        """Only the given variables and its own directory, so no secret."""
        script = (
            "import json, os, sys; job = json.load(sys.stdin); names = sorted("
            "set(os.environ) - {'LC_CTYPE'}); own = os.environ['TMPDIR'] == os.getcwd();"
            "os.write(job['result'], json.dumps([names, own]).encode());"
            "print(json.dumps({'problem': None}))"
        )

        with _child(script):
            await self._run(_ROTATE, self.pdf)

        self.assertEqual(
            self.made.read_text("utf-8"), '[["HOME", "PATH", "TMPDIR"], true]'
        )

    async def test_unknown_problem(self) -> None:
        """A code that is not in the contract is a bug."""
        with (
            _child("""print('{"problem": {"code": "other", "title": ""}}')"""),
            self.assertRaises(ValueError),
        ):
            await self._run(_ROTATE, self.pdf)


class PdfToolsPortTest(ModelTestCase):
    """The adapter follows its port."""

    def test_port(self) -> None:
        """Same methods and parameters."""
        self.assert_implements(ProcessPdfTools, PdfTools)
        self.assertEqual(ProblemCode("invalid_image"), ProblemCode.INVALID_IMAGE)
