"""Which network addresses LLM requests may go to."""

import ipaddress

# A deprecated form that wraps an IPv4 address, such as ::127.0.0.1.
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


def is_public_address(value: str) -> bool:
    """Tell whether an IP address belongs to the public internet."""
    address = ipaddress.ip_address(value.partition("%")[0])
    if isinstance(address, ipaddress.IPv6Address):
        if address in _IPV4_COMPATIBLE:
            return False
        # These forms carry an IPv4 address that may be private.
        embedded = address.ipv4_mapped or address.sixtofour
        if embedded is not None:
            address = embedded
        elif address in ipaddress.ip_network("64:ff9b::/96"):
            address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address.is_global and not address.is_multicast
