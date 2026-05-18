"""Custom Jinja2 filters for network config templates.

All IP math uses ipaddress stdlib. No regexes needed here.
"""

from __future__ import annotations

import ipaddress
import logging
import re

logger = logging.getLogger(__name__)


def ip_filter(value) -> str:
    """Strip prefix length: '172.18.7.4/24' -> '172.18.7.4'."""
    if not value:
        return value
    s = str(value)
    return s.split("/")[0] if "/" in s else s


def netmask_filter(value) -> str:
    """CIDR to dotted netmask: '172.18.7.4/24' -> '255.255.255.0'."""
    if not value:
        return value
    s = str(value)
    if "/" not in s:
        return "255.255.255.255"
    try:
        return str(ipaddress.IPv4Network(s, strict=False).netmask)
    except (ipaddress.AddressValueError, ValueError):
        return value


def _peer_ip(iface: ipaddress.IPv4Interface | ipaddress.IPv6Interface) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Calculate the remote peer IP on a point-to-point link.

    Works for /30, /31 (IPv4) and /126, /127 (IPv6).
    For other prefix lengths, toggles the last bit.
    """
    net = iface.network
    hosts = list(net.hosts())
    if len(hosts) == 2:
        # /31 or /30 (or /127, /126)
        return hosts[1] if iface.ip == hosts[0] else hosts[0]
    # Fallback: toggle LSB
    ip_int = int(iface.ip)
    offset = ip_int - int(net.network_address)
    delta = 1 if offset % 2 == 0 else -1
    return iface.ip.__class__(ip_int + delta)


def peer_ip_filter(value) -> str:
    """Remote peer IP for a P2P link: '10.0.0.0/31' -> '10.0.0.1'."""
    if not value:
        return value
    s = str(value)
    if "/" not in s:
        return s
    try:
        return str(_peer_ip(ipaddress.IPv4Interface(s)))
    except (ipaddress.AddressValueError, ValueError):
        logger.warning("peer_ip_filter: invalid address '%s', returning bare IP", value)
        return ip_filter(value)


def _peer_ip_with_mask(value, cls) -> str:
    if not value:
        return value
    s = str(value)
    if "/" not in s:
        return s
    try:
        iface = cls(s)
        return f"{_peer_ip(iface)}/{iface.network.prefixlen}"
    except (ipaddress.AddressValueError, ValueError):
        return value


def peer_ip_with_mask_filter(value) -> str:
    """Remote peer IP with prefix: '10.0.0.1/31' -> '10.0.0.0/31'."""
    return _peer_ip_with_mask(value, ipaddress.IPv4Interface)


def peer_ipv6_with_mask_filter(value) -> str:
    """Remote peer IPv6 with prefix: '2001:db8::1/127' -> '2001:db8::/127'."""
    return _peer_ip_with_mask(value, ipaddress.IPv6Interface)


def regex_search_filter(value, pattern) -> list[str]:
    """Search string with regex, return list of match groups (or full match)."""
    if not value:
        return []
    m = re.search(pattern, str(value))
    if not m:
        return []
    return list(m.groups()) if m.groups() else [m.group(0)]


def asn_dot_filter(value) -> str:
    """Convert 4-byte ASN integer to dot notation: 4252545016 -> '65400.12008'."""
    if value is None:
        return ""
    if not value:
        return str(value)
    try:
        asn = int(value)
    except (TypeError, ValueError):
        return str(value)
    if asn <= 65535:
        return str(asn)
    return f"{asn >> 16}.{asn & 0xFFFF}"


FILTERS = {
    "ip": ip_filter,
    "netmask": netmask_filter,
    "peer_ip": peer_ip_filter,
    "peer_ip_with_mask": peer_ip_with_mask_filter,
    "peer_ipv6_with_mask": peer_ipv6_with_mask_filter,
    "asn_dot": asn_dot_filter,
    "regex_search": regex_search_filter,
}
