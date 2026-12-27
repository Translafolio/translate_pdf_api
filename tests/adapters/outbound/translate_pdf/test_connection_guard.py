"""Addresses are checked as they are connected to."""

import errno
import socket
import sys
import unittest
from multiprocessing.connection import Connection
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.translate_pdf.connection_guard import (
    ConnectionGuard,
)

from ....support.processes import in_new_process


def _connect_to_loopback(result: Connection) -> None:
    guard = ConnectionGuard()
    guard.install()
    with socket.socket() as connection:
        try:
            connection.connect(("127.0.0.1", 9))
        except PermissionError as error:
            result.send((error.errno, guard.refused))
            return
        except OSError:
            pass
    result.send((None, guard.refused))


class ConnectionGuardTest(unittest.TestCase):
    """The audit hook, called as Python calls it."""

    def setUp(self) -> None:
        """A guard that is not installed."""
        self.guard = ConnectionGuard()

    def _check(self, family: int, address: object, event: str = "socket.connect") -> None:
        with socket.socket(family) as connection:
            self.guard._check(event, (connection, address))

    def test_public_address(self) -> None:
        """Allowed."""
        self._check(socket.AF_INET, ("8.8.8.8", 443))
        self._check(socket.AF_INET6, ("2001:4860:4860::8888", 443, 0, 0))

        self.assertFalse(self.guard.refused)

    def test_refused(self) -> None:
        """Private addresses, names and anything else."""
        for address in (("127.0.0.1", 80), ("localhost", 80), (), "path"):
            with self.subTest(address=address):
                self.guard.refused = False
                with self.assertRaises(PermissionError) as caught:
                    self._check(socket.AF_INET, address)
                self.assertEqual(caught.exception.errno, errno.EACCES)
                self.assertTrue(self.guard.refused)

    @patch.dict("os.environ", DOCKER_LOCAL_OLLAMA="true")
    @patch("socket.gethostbyname", return_value="192.168.5.2")
    def test_local_ollama(self, resolve: object) -> None:
        self._check(socket.AF_INET, ("192.168.5.2", 11434))
        for address in (("192.168.5.2", 80), ("192.168.5.3", 11434)):
            with self.assertRaises(PermissionError):
                self._check(socket.AF_INET, address)

    def test_other_events(self) -> None:
        """Only connections of internet sockets are checked."""
        self._check(socket.AF_INET, ("127.0.0.1", 80), "socket.bind")
        self._check(socket.AF_UNIX, "/path")
        self.guard._check("socket.connect", (object(), ("127.0.0.1", 80)))

        self.assertFalse(self.guard.refused)

    def test_install(self) -> None:
        """It watches every audit event."""
        with patch.object(sys, "addaudithook") as add:
            self.guard.install()

        add.assert_called_once_with(self.guard._check)

    def test_in_a_process(self) -> None:
        """A real connection is stopped before it is made."""
        self.assertEqual(in_new_process(_connect_to_loopback), (errno.EACCES, True))
