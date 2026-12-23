"""The process that draws the first page of a PDF."""

import os
import resource
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pymupdf

from translate_pdf_api.adapters.outbound.translate_pdf import (
    sandbox,
    thumbnail_process,
)

from ....support.pdfs import write_pdf
from ....support.scripts import run_as_script


@contextmanager
def _process(path: Path) -> Iterator[dict[str, Mock]]:
    """Keep what the process does to itself away from the tests."""
    with (
        patch.object(resource, "setrlimit") as setrlimit,
        patch.object(os, "dup", return_value=99) as dup,
        patch.object(os, "dup2") as dup2,
        patch.object(os, "fdopen", MagicMock()) as fdopen,
        patch.object(sys, "argv", ["thumbnail", str(path)]),
    ):
        write = fdopen.return_value.__enter__.return_value.write
        yield {
            "setrlimit": setrlimit,
            "dup": dup,
            "dup2": dup2,
            "fdopen": fdopen,
            "write": write,
        }


class ThumbnailProcessTest(unittest.TestCase):
    """What it limits and what it draws."""

    def setUp(self) -> None:
        """A directory for the PDFs."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "file.pdf"

    def test_first_page(self) -> None:
        """A JPEG in the shape of the page, on the private copy of the output."""
        write_pdf(self.path, pages=2)

        with (
            patch.object(thumbnail_process, "isolate") as isolate,
            _process(self.path) as process,
        ):
            thumbnail_process.main()

        isolate.assert_called_once_with(network=False, readable=[self.path])
        process["fdopen"].assert_called_once_with(99, "wb")
        process["write"].assert_called_once()
        image = process["write"].call_args.args[0]
        self.assertTrue(image.startswith(b"\xff\xd8\xff"))
        picture = pymupdf.Pixmap(image)
        # A blank page is A4, or 595 by 842 points.
        self.assertAlmostEqual(picture.width / picture.height, 595 / 842, places=2)

    def test_unusable_pdf(self) -> None:
        """An exit code, and no output."""
        self.path.write_bytes(b"not a PDF")

        with (
            patch.object(thumbnail_process, "isolate"),
            _process(self.path) as process,
            self.assertRaises(SystemExit) as caught,
        ):
            thumbnail_process.main()

        self.assertEqual(caught.exception.code, 1)
        process["fdopen"].assert_not_called()

    def test_limits_before_reading(self) -> None:
        """Memory, time, files and dumps, and a private standard output."""
        write_pdf(self.path)
        with patch.object(thumbnail_process, "isolate"), _process(self.path) as process:
            thumbnail_process.main()

        limits = {
            call.args[0]: call.args[1] for call in process["setrlimit"].call_args_list
        }
        self.assertEqual(
            limits,
            {
                resource.RLIMIT_AS: (2048 * 1024 * 1024,) * 2,
                resource.RLIMIT_CPU: (60, 60),
                resource.RLIMIT_CORE: (0, 0),
                resource.RLIMIT_FSIZE: (0, 0),
                resource.RLIMIT_NOFILE: (64, 64),
            },
        )
        process["dup"].assert_called_once_with(1)
        process["dup2"].assert_called_once_with(2, 1)

    def test_as_a_script(self) -> None:
        """``python -m`` draws the page."""
        write_pdf(self.path)

        with patch.object(sandbox, "isolate"), _process(self.path) as process:
            run_as_script(thumbnail_process.__name__)

        process["write"].assert_called_once()
