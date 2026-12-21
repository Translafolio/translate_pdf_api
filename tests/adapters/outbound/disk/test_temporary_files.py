"""Temporary directories of processes."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.disk import temporary_files
from translate_pdf_api.adapters.outbound.disk.temporary_files import (
    own_temporary_directory,
)

_PREFIX = "translate-pdf-api-"


class TemporaryDirectoryTest(unittest.TestCase):
    """In a parent directory of the test's own."""

    def setUp(self) -> None:
        """Point the system's temporary directory at it."""
        parent = tempfile.TemporaryDirectory()
        self.addCleanup(parent.cleanup)
        self.parent = Path(parent.name)
        replaced = patch.object(tempfile, "tempdir", parent.name)
        replaced.start()
        self.addCleanup(replaced.stop)

    def _directories(self) -> list[Path]:
        return sorted(self.parent.glob(f"{_PREFIX}*"))

    def test_used_and_removed(self) -> None:
        """Temporary files go there until the block ends."""
        with own_temporary_directory():
            directory = Path(tempfile.gettempdir())
            self.assertEqual(self._directories(), [directory])
            with tempfile.NamedTemporaryFile() as file:
                self.assertEqual(Path(file.name).parent, directory)

        self.assertEqual(self._directories(), [])
        self.assertEqual(tempfile.gettempdir(), str(self.parent))

    def test_leftovers(self) -> None:
        """Directories of dead processes go; those of living ones stay."""
        leftover = self.parent / f"{_PREFIX}dead"
        (leftover / "inner").mkdir(parents=True)
        with own_temporary_directory():
            living = Path(tempfile.gettempdir())
            tempfile.tempdir = str(self.parent)
            with (
                self.assertNoLogs(temporary_files.logger),
                own_temporary_directory(),
            ):
                self.assertTrue(living.exists())
            tempfile.tempdir = str(living)

        self.assertFalse(leftover.exists())

    def test_leftover_is_logged(self) -> None:
        """With their number."""
        (self.parent / f"{_PREFIX}dead").mkdir()

        with (
            self.assertLogs(temporary_files.logger, "INFO") as logs,
            own_temporary_directory(),
        ):
            pass

        self.assertIn("count: 1", logs.output[0])

    def test_not_a_directory(self) -> None:
        """Files and links with the name are left alone."""
        file = self.parent / f"{_PREFIX}file"
        file.write_text("x")
        target = self.parent / "target"
        target.mkdir()
        link = self.parent / f"{_PREFIX}link"
        link.symlink_to(target)

        with own_temporary_directory():
            pass

        self.assertTrue(file.exists() and link.is_symlink() and target.exists())

    def test_directory_of_another_user(self) -> None:
        """Never touched."""
        other = self.parent / f"{_PREFIX}other"
        other.mkdir()

        with patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            temporary_files._remove_leftovers(self.parent)

        self.assertTrue(other.exists())

    def test_taken_by_another_process(self) -> None:
        """Another directory is made."""
        real_lock = temporary_files._lock
        answers: list[bool] = []

        def lock(directory: str | Path) -> int | None:
            answers.append(True)
            return None if len(answers) == 1 else real_lock(directory)

        with patch.object(temporary_files, "_lock", lock):
            directory, descriptor = temporary_files._create(str(self.parent))
        os.close(descriptor)

        self.assertEqual(len(answers), 2)
        self.assertIn(Path(directory), self._directories())
