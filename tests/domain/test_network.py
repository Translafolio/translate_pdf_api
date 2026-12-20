"""Which addresses are public."""

import ipaddress
import unittest

from translate_pdf_api.domain.network import is_public_address


class NetworkTest(unittest.TestCase):
    """No form of a private address passes."""

    def test_public(self) -> None:
        """Public addresses, also in the forms that carry an IPv4 address."""
        for address in (
            "8.8.8.8",
            "2001:4860:4860::8888",
            "::ffff:8.8.8.8",
            "2002:808:808::1",
            "64:ff9b::808:808",
        ):
            with self.subTest(address=address):
                self.assertTrue(is_public_address(address))

    def test_not_public(self) -> None:
        """Loopback, private, link-local, shared, multicast and wrapped ones."""
        for address in (
            "127.0.0.1",
            str(ipaddress.IPv4Address(0)),
            "10.0.0.1",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "100.64.0.1",
            "224.0.0.1",
            "::1",
            "::",
            "::127.0.0.1",
            "::8.8.8.8",
            "fe80::1%eth0",
            "fd00::1",
            "ff02::1",
            "::ffff:127.0.0.1",
            "2002:7f00:1::1",
            "64:ff9b::7f00:1",
        ):
            with self.subTest(address=address):
                self.assertFalse(is_public_address(address))

    def test_not_an_address(self) -> None:
        """A host name has to be resolved first."""
        with self.assertRaises(ValueError):
            is_public_address("localhost")
