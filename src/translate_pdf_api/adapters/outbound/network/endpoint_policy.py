"""Check which addresses a custom LLM endpoint leads to."""

import socket
from urllib.parse import urlsplit

from ....domain.network import is_public_address


class PublicEndpointPolicy:
    """Allow public HTTPS endpoints, and private ones only if configured."""

    def __init__(self, *, allow_private: bool) -> None:
        self._allow_private = allow_private

    def allows(self, base_url: str) -> bool:
        """Check a URL and every address its host name resolves to now."""
        try:
            url = urlsplit(base_url)
            host, port = url.hostname, url.port
        except ValueError:
            return False
        if (
            url.scheme not in {"http", "https"}
            or not host
            or port == 0
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or any(not "\x21" <= character <= "\x7e" for character in base_url)
        ):
            return False
        addresses = _resolve(host, port or 443)
        if not addresses:
            return False
        if all(is_public_address(address) for address in addresses):
            return url.scheme == "https"
        return self._allow_private


def _resolve(host: str, port: int) -> set[str]:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return set()
    return {str(entry[4][0]) for entry in found}
