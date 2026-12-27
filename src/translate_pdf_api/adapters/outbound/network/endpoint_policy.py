"""Check which addresses a custom LLM endpoint leads to."""

import socket
from urllib.parse import urlsplit

from ....domain.llm import CredentialInput, LlmProvider
from ....domain.network import is_public_address
from .model_probe import DEFAULT_BASES, probe
from .ollama import routed_url


class PublicEndpointPolicy:
    """Require HTTPS by default and separate permission for private addresses."""

    def __init__(self, *, allow_private: bool) -> None:
        self._allow_private = allow_private

    def allows(
        self,
        base_url: str,
        *,
        verify_tls: bool = True,
        provider: LlmProvider | None = None,
    ) -> bool:
        """Check a URL and every address its host name resolves to now."""
        return bool(self._addresses(base_url, verify_tls, provider))

    def test_connection(self, value: CredentialInput) -> list[str] | None:
        """Resolve again and pin a checked address for the duration of this request."""
        base = value.base_url or DEFAULT_BASES[value.provider]
        addresses = self._addresses(base, value.verify_tls, value.provider)
        target = routed_url(value.provider, base)
        if not addresses:
            return None
        return probe(value, str(target), min(addresses, key=len))

    def _addresses(
        self, base_url: str, verify_tls: bool, provider: LlmProvider | None
    ) -> set[str]:
        target = routed_url(provider, base_url)
        try:
            url = urlsplit(str(target))
            host, port = url.hostname, url.port
        except ValueError:
            return set()
        if (
            url.scheme not in {"http", "https"}
            or (verify_tls and url.scheme == "http")
            or not host
            or port == 0
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or any(not "\x21" <= character <= "\x7e" for character in base_url)
        ):
            return set()
        addresses = _resolve(host, port or (443 if url.scheme == "https" else 80))
        if (
            target != base_url
            or self._allow_private
            or all(map(is_public_address, addresses))
        ):
            return addresses
        return set()


def _resolve(host: str, port: int) -> set[str]:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError, UnicodeError:
        return set()
    return {str(entry[4][0]) for entry in found}
