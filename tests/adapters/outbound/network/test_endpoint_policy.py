"""Which endpoints may be contacted."""

import socket
from unittest.mock import patch

from translate_pdf_api.adapters.outbound.network.endpoint_policy import (
    PublicEndpointPolicy,
)
from translate_pdf_api.application.ports import EndpointPolicy

from ....support.models import ModelTestCase

_Entry = tuple[int, int, int, str, tuple[str, int]]


def _addresses(*found: str) -> list[_Entry]:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in found]


class PublicEndpointPolicyTest(ModelTestCase):
    """Names resolve to what the test says."""

    def setUp(self) -> None:
        """Every name is public at first."""
        resolver = patch.object(
            socket, "getaddrinfo", return_value=_addresses("8.8.8.8")
        )
        self.resolver = resolver.start()
        self.addCleanup(resolver.stop)
        self.public = PublicEndpointPolicy(allow_private=False)
        self.private = PublicEndpointPolicy(allow_private=True)

    def test_public_https(self) -> None:
        """Allowed, on the given or the default port."""
        self.assertTrue(self.public.allows("https://llm.example.com/v1"))
        self.resolver.assert_called_with(
            "llm.example.com", 443, type=socket.SOCK_STREAM
        )
        self.assertTrue(self.public.allows("https://llm.example.com:8443"))
        self.resolver.assert_called_with(
            "llm.example.com", 8443, type=socket.SOCK_STREAM
        )

    def test_public_http(self) -> None:
        """Never without TLS, unless private hosts are allowed."""
        self.assertFalse(self.public.allows("http://llm.example.com"))
        self.assertFalse(self.private.allows("http://llm.example.com"))

    def test_private(self) -> None:
        """One private address is enough to need the permission."""
        self.resolver.return_value = _addresses("8.8.8.8", "10.0.0.1")

        self.assertFalse(self.public.allows("https://llm.example.com"))
        self.assertTrue(self.private.allows("http://llm.example.com"))

    def test_malformed(self) -> None:
        """Refused before anything is resolved."""
        for url in (
            "ftp://example.com",
            "example.com",
            "https://",
            "https://example.com:0",
            "https://example.com:65536",
            "https://example.com:a",
            "https://[::1",
            "https://user@example.com",
            "https://:password@example.com",
            "https://example.com?a=1",
            "https://example.com#a",
            "https://exa mple.com",
            "https://exämple.com",
            "https://example.com/\n",
        ):
            with self.subTest(url=url):
                self.assertFalse(self.private.allows(url))
        self.resolver.assert_not_called()

    def test_unresolvable(self) -> None:
        """Unknown names are refused, also with the permission."""
        for failure in (OSError(), UnicodeError()):
            with self.subTest(failure=failure):
                self.resolver.side_effect = failure
                self.assertFalse(self.private.allows("https://unknown.invalid"))
        self.resolver.side_effect = None
        self.resolver.return_value = []
        self.assertFalse(self.private.allows("https://unknown.invalid"))

    def test_port(self) -> None:
        """The adapter follows its port."""
        self.assert_implements(PublicEndpointPolicy, EndpointPolicy)
