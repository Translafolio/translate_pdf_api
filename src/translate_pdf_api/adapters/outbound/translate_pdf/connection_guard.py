"""Check of every address this process connects to."""

import errno
import socket
import sys

from ....config import docker_local_ollama
from ....domain.network import is_public_address
from ..network.ollama import DOCKER_HOST, OLLAMA_PORT

_INTERNET = {socket.AF_INET, socket.AF_INET6}


class ConnectionGuard:
    """Refuse connections to private addresses, right before they are made.

    A base URL is checked before the run, but its host name is looked up again for
    each connection and may lead somewhere else by then. The PostgreSQL client
    doesn't use Python's sockets, so it can still reach a private database.
    """

    def __init__(self) -> None:
        self.refused = False

    def install(self) -> None:
        """Watch this process until it ends. This can't be undone."""
        sys.addaudithook(self._check)

    def _check(self, event: str, arguments: tuple[object, ...]) -> None:
        if event != "socket.connect":
            return
        connection, address = arguments
        if (
            not isinstance(connection, socket.SocketType)
            or connection.family not in _INTERNET
        ):
            return
        if not _is_allowed(address):
            self.refused = True
            raise PermissionError(errno.EACCES, "Private addresses are not allowed")


def _is_allowed(address: object) -> bool:
    if not isinstance(address, tuple) or not address:
        return False
    try:
        if docker_local_ollama() and address[1:2] == (OLLAMA_PORT,):
            return address[0] == socket.gethostbyname(DOCKER_HOST) or is_public_address(
                str(address[0])
            )
        return is_public_address(str(address[0]))
    except ValueError, OSError:
        # A host name, which would be looked up only after this check.
        return False
