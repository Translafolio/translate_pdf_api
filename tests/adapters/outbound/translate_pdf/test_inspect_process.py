"""The process that checks an upload."""

import json
import os
import resource
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from translate_pdf_api.adapters.outbound.translate_pdf import inspect_process, sandbox

from ....support.pdfs import write_pdf
from ....support.scripts import run_as_script


@contextmanager
def _process(path: Path) -> Iterator[dict[str, Mock]]:
    """Keep what the process does to itself away from the tests."""
    with (
        patch.object(resource, "setrlimit") as setrlimit,
        patch.object(os, "dup", return_value=99) as dup,
        patch.object(os, "dup2") as dup2,
        patch.object(os, "write") as write,
        patch.object(sys, "argv", ["inspect", str(path)]),
    ):
        yield {"setrlimit": setrlimit, "dup": dup, "dup2": dup2, "write": write}


class InspectProcessTest(unittest.TestCase):
    """What it limits and what it answers."""

    def setUp(self) -> None:
        """A directory for the PDFs."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "file.pdf"

    def _inspect(self) -> object:
        with (
            patch.object(inspect_process, "isolate") as isolate,
            _process(self.path) as process,
        ):
            inspect_process.main()
        isolate.assert_called_once_with(network=False, readable=[self.path])
        descriptor, answer = process["write"].call_args.args
        self.assertEqual(descriptor, 99)
        return json.loads(answer)

    def test_good_pdf(self) -> None:
        """Its number of pages."""
        write_pdf(self.path, pages=3)

        self.assertEqual(self._inspect(), {"page_count": 3, "problem": None})

    def test_javascript(self) -> None:
        """Refused."""
        write_pdf(self.path, script="app.alert(1)")

        self.assertEqual(
            self._inspect(),
            {"page_count": None, "problem": "PDFs with JavaScript are not accepted"},
        )

    def test_invalid_pdf(self) -> None:
        """With the SDK's own message, which holds nothing of the file."""
        self.path.write_bytes(b"secret text, not a PDF")

        answer = self._inspect()

        if not isinstance(answer, dict):
            self.fail("No answer")
        self.assertIsNone(answer["page_count"])
        self.assertTrue(answer["problem"])
        self.assertNotIn("secret", answer["problem"])

    def test_limits_before_reading(self) -> None:
        """Memory, time, files and dumps, and a private standard output."""
        write_pdf(self.path)
        with patch.object(inspect_process, "isolate"), _process(self.path) as process:
            inspect_process.main()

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
        """``python -m`` runs the check."""
        write_pdf(self.path)

        with patch.object(sandbox, "isolate"), _process(self.path) as process:
            run_as_script(inspect_process.__name__)

        process["write"].assert_called_once()
