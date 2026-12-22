"""The process that uses a tool."""

import errno
import io
import json
import os
import resource
import signal
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import chdir, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from translate_pdf.shared.pdf.utils import image_pages, page_tools

from translate_pdf_api.adapters.outbound.translate_pdf import sandbox, tool_process
from translate_pdf_api.adapters.outbound.translate_pdf.tool_messages import ToolJson
from translate_pdf_api.adapters.outbound.translate_pdf.tool_process import SizeLimit

from ....support.pdfs import read_pages, write_numbered_pdf, write_pdf
from ....support.pictures import png
from ....support.scripts import run_as_script


class ToolProcessTest(unittest.TestCase):
    """What it limits, makes and answers."""

    def setUp(self) -> None:
        """A PDF of three pages, a picture and a working directory."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.pdf = write_numbered_pdf(self.directory / "0.pdf", 3)
        self.picture = self.directory / "1.pdf"
        self.picture.write_bytes(png(20, 10))
        self.made = self.directory / "made"
        self.working = self.directory / "working"

    @contextmanager
    def _process(self, tool: ToolJson, *sources: Path) -> Iterator[dict[str, Mock]]:
        """Keep what the process does to itself away from the tests."""
        self.working.mkdir()
        job = {
            "tool": tool,
            "sources": [str(source) for source in sources],
            "result": os.open(self.made, os.O_WRONLY | os.O_CREAT | os.O_TRUNC),
        }
        stdin = Mock(buffer=io.BytesIO(json.dumps(job).encode()))
        with (
            chdir(self.working),
            patch.object(resource, "setrlimit") as setrlimit,
            patch.object(signal, "signal") as handle,
            patch.object(os, "dup", return_value=99) as dup,
            patch.object(os, "dup2") as dup2,
            patch.object(os, "write") as write,
            patch.object(sys, "stdin", stdin),
        ):
            yield {
                "setrlimit": setrlimit,
                "signal": handle,
                "dup": dup,
                "dup2": dup2,
                "write": write,
            }

    def _use(self, tool: ToolJson, *sources: Path) -> object:
        """Use a tool and return the problem, if any."""
        with (
            patch.object(tool_process, "isolate") as isolate,
            self._process(tool, *sources) as process,
        ):
            tool_process.main()
        isolate.assert_called_once()
        self.assertFalse(isolate.call_args.kwargs["network"])
        self.assertEqual(list(isolate.call_args.kwargs["readable"]), list(sources))
        descriptor, answer = process["write"].call_args.args
        self.assertEqual(descriptor, 99)
        outcome = json.loads(answer)
        self.assertEqual(list(outcome), ["problem"])
        return outcome["problem"]

    def test_merge(self) -> None:
        """The same PDF is checked once."""
        with patch.object(
            tool_process, "has_javascript", return_value=False
        ) as has_javascript:
            self.assertIsNone(self._use({"name": "merge"}, self.pdf, self.pdf))

        self.assertEqual(len(read_pages(self.made)), 6)
        has_javascript.assert_called_once_with(self.pdf)

    def test_split(self) -> None:
        """Only the ZIP file stays, not its parts."""
        tool: ToolJson = {"name": "split", "ranges": [(1, 2), (3, 3)]}

        self.assertIsNone(self._use(tool, self.pdf))

        with ZipFile(self.made) as archive:
            self.assertEqual(
                archive.namelist(), ["001_pages-1-2.pdf", "002_pages-3-3.pdf"]
            )
        self.assertEqual(list((self.working / "parts").iterdir()), [])

    def test_compress(self) -> None:
        """With the level."""
        with patch.object(
            page_tools, "compress_pdf", wraps=page_tools.compress_pdf
        ) as compress:
            problem = self._use({"name": "compress", "level": "high"}, self.pdf)

        self.assertIsNone(problem)
        self.assertEqual(compress.call_args.args[1], "high")
        self.assertEqual(len(read_pages(self.made)), 3)

    def test_rotate(self) -> None:
        """The chosen pages."""
        tool: ToolJson = {"name": "rotate", "quarter_turns": 1, "pages": [2]}

        self.assertIsNone(self._use(tool, self.pdf))

        self.assertEqual(read_pages(self.made), [("1", 0), ("2", 90), ("3", 0)])

    def test_arrange(self) -> None:
        """The chosen pages in order."""
        self.assertIsNone(self._use({"name": "arrange", "pages": [3, 1]}, self.pdf))

        self.assertEqual(read_pages(self.made), [("3", 0), ("1", 0)])

    def test_images(self) -> None:
        """Pictures get their turns and the layout."""
        tool: ToolJson = {
            "name": "images",
            "page_size": "letter",
            "landscape": True,
            "margin": "large",
            "quarter_turns": [0, 3],
        }
        with patch.object(
            image_pages, "images_to_pdf", wraps=image_pages.images_to_pdf
        ) as make:
            problem = self._use(tool, self.picture, self.picture)

        self.assertIsNone(problem)
        self.assertEqual(len(read_pages(self.made)), 2)
        images, layout, _ = make.call_args.args
        self.assertEqual(
            [(image.path, image.quarter_turns) for image in images],
            [(self.picture, 0), (self.picture, 3)],
        )
        self.assertEqual(
            (layout.page_size, layout.landscape, layout.margin),
            ("letter", True, "large"),
        )

    def test_unusable_sources(self) -> None:
        """Nothing is written, and the message is a fixed one."""
        script = write_pdf(self.directory / "2.pdf", script="app.alert(1)")
        damaged = self.directory / "3.pdf"
        damaged.write_bytes(b"secret text")
        images: ToolJson = {
            "name": "images",
            "page_size": "a4",
            "landscape": False,
            "margin": "none",
            "quarter_turns": [0],
        }
        cases: tuple[tuple[ToolJson, Path, str], ...] = (
            ({"name": "merge"}, script, "invalid_pdf"),
            ({"name": "merge"}, damaged, "invalid_pdf"),
            ({"name": "arrange", "pages": [4]}, self.pdf, "page_out_of_range"),
            (images, damaged, "invalid_image"),
        )
        for tool, source, code in cases:
            with self.subTest(code=code, source=source.name):
                problem = self._use(tool, source)
                if not isinstance(problem, dict):
                    self.fail("No problem")
                self.assertEqual(problem["code"], code)
                self.assertNotIn("secret", problem["title"])
                self.assertEqual(self.made.read_bytes(), b"")
            self.working.rmdir()

    def test_too_large(self) -> None:
        """The signal explains an error that looks like any other."""
        size_limit = SizeLimit()

        def fail(*_: object) -> None:
            size_limit.on_signal(signal.SIGXFSZ, None)
            raise OSError(errno.EFBIG, "File too large")

        with (
            patch.object(tool_process, "SizeLimit", return_value=size_limit),
            patch.object(page_tools, "arrange_pdf", fail),
        ):
            problem = self._use({"name": "arrange", "pages": [1]}, self.pdf)

        self.assertEqual(
            problem,
            {
                "code": "file_too_large",
                "title": "The new file would be larger than 200 MiB",
            },
        )

    def test_other_errors(self) -> None:
        """A full disk is not the user's fault, so the process fails."""
        with (
            patch.object(page_tools, "arrange_pdf", side_effect=OSError(errno.ENOSPC)),
            self.assertRaises(OSError),
        ):
            self._use({"name": "arrange", "pages": [1]}, self.pdf)

    def test_limits_before_reading(self) -> None:
        """Memory, time, files and dumps, and a private standard output."""
        with (
            patch.object(tool_process, "isolate"),
            self._process({"name": "merge"}, self.pdf, self.pdf) as process,
        ):
            tool_process.main()

        limits = {
            call.args[0]: call.args[1] for call in process["setrlimit"].call_args_list
        }
        self.assertEqual(
            limits,
            {
                resource.RLIMIT_AS: (2048 * 1024 * 1024,) * 2,
                resource.RLIMIT_CPU: (300, 300),
                resource.RLIMIT_CORE: (0, 0),
                resource.RLIMIT_FSIZE: (200 * 1024 * 1024,) * 2,
                resource.RLIMIT_NOFILE: (64, 64),
            },
        )
        self.assertEqual(process["signal"].call_args.args[0], signal.SIGXFSZ)
        process["dup"].assert_called_once_with(1)
        process["dup2"].assert_called_once_with(2, 1)

    def test_as_a_script(self) -> None:
        """``python -m`` uses the tool."""
        with (
            patch.object(sandbox, "isolate"),
            self._process({"name": "merge"}, self.pdf, self.pdf) as process,
        ):
            run_as_script(tool_process.__name__)

        process["write"].assert_called_once()
