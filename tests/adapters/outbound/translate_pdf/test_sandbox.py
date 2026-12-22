"""Isolation with Landlock."""

import ctypes
import errno
import os
import runpy
import socket
import struct
import sys
import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from io import StringIO
from multiprocessing.connection import Connection
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
from unittest.mock import Mock, call, patch

from translate_pdf_api.adapters.outbound.translate_pdf import sandbox
from translate_pdf_api.adapters.outbound.translate_pdf.sandbox import (
    isolate,
    landlock_version,
)

from ....support.processes import in_new_process
from ....support.scripts import run_as_script


def _try_to_get_out(result: Connection) -> None:
    parent = os.getppid()
    isolate(network=False)
    found: list[str] = []
    try:
        with open(f"/proc/{parent}/environ", "rb"):
            found.append("read the parent")
    except PermissionError:
        pass
    with socket.socket() as connection:
        try:
            connection.connect(("127.0.0.1", 9))
        except PermissionError:
            pass
        except OSError:
            found.append("reached the network")
    result.send(found)


def _try_files(result: Connection) -> None:
    folder = Path(os.environ["TEST_SANDBOX_FOLDER"])
    given, private = folder / "given.pdf", folder / "private.pdf"
    os.chdir(folder / "own")
    isolate(network=False, readable=[given])
    attempts: dict[str, Callable[[], object]] = {
        "read the given file": given.read_bytes,
        "write in its folder": lambda: Path("new").write_bytes(b"x"),
        "change the given file": lambda: given.write_bytes(b"x"),
        "read another file": private.read_bytes,
        "delete another file": private.unlink,
        "list the folder": lambda: os.listdir(folder),
        "move a file out": lambda: Path("new").rename(folder / "new"),
    }
    possible: list[str] = []
    for name, attempt in attempts.items():
        try:
            attempt()
        except OSError:
            continue
        possible.append(name)
    result.send(possible)


class IsolationTest(unittest.TestCase):
    """What a real kernel enforces."""

    @unittest.skipIf(landlock_version() < 3, "needs Landlock with all file rules")
    def test_files(self) -> None:
        """Only those it is given, and its working directory."""
        with TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "own").mkdir()
            for file in ("given.pdf", "private.pdf"):
                (folder / file).write_bytes(b"%PDF-")
            with patch.dict(os.environ, {"TEST_SANDBOX_FOLDER": name}):
                possible = in_new_process(_try_files)

            self.assertEqual(possible, ["read the given file", "write in its folder"])
            self.assertEqual((folder / "given.pdf").read_bytes(), b"%PDF-")

    @unittest.skipIf(landlock_version() < 4, "needs Landlock with network rules")
    def test_cut_off(self) -> None:
        """Neither other processes nor TCP."""
        self.assertEqual(in_new_process(_try_to_get_out), [])


class _Kernel:
    """Answers of the system calls, and what they were given."""

    def __init__(self, *answers: int, prctl: int = 0) -> None:
        self.libc = Mock()
        self.libc.syscall.side_effect = answers
        self.libc.prctl.return_value = prctl


@contextmanager
def _kernel(kernel: _Kernel, error: int = 0) -> Iterator[Mock]:
    with (
        patch.object(sandbox, "_libc", kernel.libc),
        patch.object(ctypes, "get_errno", return_value=error),
        patch.object(os, "close") as close,
        patch.object(sandbox, "_allow"),
    ):
        yield close


class LandlockVersionTest(unittest.TestCase):
    """The version of the kernel."""

    def test_supported(self) -> None:
        """What the kernel answers."""
        with _kernel(_Kernel(6)):
            self.assertEqual(landlock_version(), 6)

    def test_missing(self) -> None:
        """No Landlock, or it is turned off."""
        for number in (errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM):
            with self.subTest(number=number), _kernel(_Kernel(-1), number):
                self.assertEqual(landlock_version(), 0)

    def test_other_error(self) -> None:
        """Not hidden."""
        with _kernel(_Kernel(-1), errno.EINVAL), self.assertRaises(OSError) as caught:
            landlock_version()

        self.assertEqual(caught.exception.errno, errno.EINVAL)


class IsolateTest(unittest.TestCase):
    """The rules that are asked for."""

    def _sizes(self, kernel: _Kernel) -> int:
        return int(kernel.libc.syscall.call_args_list[1].args[2].value)

    def test_without_landlock(self) -> None:
        """Nothing happens."""
        kernel = _Kernel(-1)
        with _kernel(kernel, errno.ENOSYS):
            isolate(network=False)

        self.assertEqual(kernel.libc.syscall.call_count, 1)

    def test_without_network(self) -> None:
        """Both rules on a new kernel, only files on an old one."""
        for version, network, size in ((4, False, 16), (3, False, 8), (4, True, 8)):
            with self.subTest(version=version, network=network):
                kernel = _Kernel(version, 7, 0)
                with _kernel(kernel) as close:
                    isolate(network=network)
                self.assertEqual(self._sizes(kernel), size)
                kernel.libc.prctl.assert_called_once_with(38, 1, 0, 0, 0)
                self.assertEqual(kernel.libc.syscall.call_args.args[1].value, 7)
                close.assert_called_once_with(7)

    def test_file_rights(self) -> None:
        """All that the kernel knows, as it refuses the others."""
        first = (1 << 13) - 1
        cases = {1: first, 2: first | 1 << 13, 3: first | 1 << 13 | 1 << 14}
        for version, rights in cases.items():
            with self.subTest(version=version):
                kernel = _Kernel(version, 7, 0)
                with _kernel(kernel):
                    isolate(network=True)
                ruleset = kernel.libc.syscall.call_args_list[1].args[1]._obj
                self.assertEqual((ruleset.files, ruleset.network), (rights, 0))

    def test_failures(self) -> None:
        """A process that can't be isolated does not go on."""
        cases = {
            "ruleset": (_Kernel(4, -1), 0),
            "privileges": (_Kernel(4, 7, prctl=-1), 1),
            "restrict": (_Kernel(4, 7, -1), 1),
        }
        for name, (kernel, closed) in cases.items():
            with self.subTest(name=name), _kernel(kernel, errno.EINVAL) as close:
                with self.assertRaises(OSError):
                    isolate(network=True)
                self.assertEqual(close.call_count, closed)


class RulesTest(unittest.TestCase):
    """The rules of an isolated process, on a kernel that records them."""

    def setUp(self) -> None:
        """A folder with a file, which is also the working directory."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name).resolve()
        self.file = self.folder / "file"
        self.file.touch()
        self.rules: dict[Path, int] = {}
        self.descriptors: list[int] = []
        self.libc = Mock()
        self.libc.prctl.return_value = 0
        self.libc.syscall.side_effect = self._answer
        self.refused: Path | None = None
        patcher = patch.object(sandbox, "_libc", self.libc)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _answer(self, number: ctypes.c_long, *arguments: object) -> int:
        if number.value == 444:
            # The version, and then a descriptor that can be closed.
            return 3 if arguments[0] is None else os.open(self.folder, os.O_RDONLY)
        if number.value == 446:
            return 0
        # Read as memory: the value of a C string ends at its first zero.
        rule = ctypes.cast(cast(ctypes.c_char_p, arguments[2]), ctypes.c_void_p)
        raw = ctypes.string_at(rule.value or 0, 12)
        rights, descriptor = struct.unpack("=Qi", raw)
        path = Path(os.readlink(f"/proc/self/fd/{descriptor}"))
        self.descriptors.append(descriptor)
        if path == self.refused:
            return -1
        self.rules[path] = self.rules.get(path, 0) | rights
        return 0

    def test_read_and_write(self) -> None:
        """A file gets no right that only a folder can have."""
        read_only = self.folder / "read"
        read_only.mkdir()
        with patch.object(Path, "cwd", return_value=self.folder):
            isolate(network=True, readable=[read_only, self.file])

        self.assertEqual(self.rules[self.folder], (1 << 15) - 1)
        self.assertEqual(self.rules[read_only], 0b1101)
        self.assertEqual(self.rules[self.file], 0b0101)

    def test_missing(self) -> None:
        """What isn't there needs no rule."""
        isolate(network=True, readable=[self.folder / "missing"])

        self.assertNotIn(self.folder / "missing", self.rules)

    def test_files_of_the_tools(self) -> None:
        """A link is followed, as the rule has to name what it leads to."""
        link = self.folder / "link"
        link.symlink_to(self.file)
        with patch.dict(os.environ, {"SSL_CERT_FILE": str(link)}):
            isolate(network=True)

        self.assertEqual(self.rules[self.file], 0b0101)

    def test_refused_rule(self) -> None:
        """The process does not go on without a rule, and leaves nothing open."""
        self.refused = self.file

        with self.assertRaises(OSError):
            isolate(network=True, readable=[self.file])

        self.libc.prctl.assert_not_called()
        for descriptor in self.descriptors:
            with self.assertRaises(OSError):
                os.fstat(descriptor)


class MainTest(unittest.TestCase):
    """Modules that are isolated before they are imported."""

    def test_isolates_first(self) -> None:
        """The module then runs as if it had been started itself."""
        steps = Mock()
        with (
            patch.object(sandbox, "isolate", steps.isolate),
            patch.object(runpy, "run_module", steps.run_module),
            patch.object(sys, "argv", ["sandbox", "some.module"]),
        ):
            sandbox.main()

        self.assertEqual(
            steps.mock_calls,
            [
                call.isolate(network=True, writable=[Path("/dev")]),
                call.run_module("some.module", run_name="__main__", alter_sys=True),
            ],
        )

    def test_as_a_script(self) -> None:
        """``python -m`` isolates itself and runs the module."""
        libc = Mock()
        libc.syscall.return_value = -1
        with (
            patch.object(ctypes, "CDLL", return_value=libc),
            patch.object(ctypes, "get_errno", return_value=errno.ENOSYS),
            patch.object(sys, "argv", ["sandbox", "this"]),
            patch("sys.stdout", StringIO()) as output,
        ):
            run_as_script(sandbox.__name__)

        libc.syscall.assert_called_once()
        self.assertIn("The Zen of Python", output.getvalue())
