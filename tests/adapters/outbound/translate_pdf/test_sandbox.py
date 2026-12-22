"""Isolation with Landlock."""

import ctypes
import errno
import os
import socket
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from multiprocessing.connection import Connection
from unittest.mock import Mock, patch

from translate_pdf_api.adapters.outbound.translate_pdf import sandbox
from translate_pdf_api.adapters.outbound.translate_pdf.sandbox import (
    isolate,
    landlock_version,
)

from ....support.processes import in_new_process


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


class IsolationTest(unittest.TestCase):
    """What a real kernel enforces."""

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
