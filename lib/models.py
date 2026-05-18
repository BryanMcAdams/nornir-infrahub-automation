"""Data contracts for normalized Infrahub objects.

These dataclasses define the exact shape of data flowing through the pipeline:
  Infrahub (JSON or SDK) → normalize → dataclass → Jinja2 templates → config
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lib.config import PEERING_ROLES, SERVER_MARKERS

_IF_SORT_RE = re.compile(r"(\d+)")


def _interface_sort_key(iface) -> tuple:
    """Natural sort key for interface names.

    Splits 'HundredGigE0/0/0/31' into ('HundredGigE', 0, '/', 0, '/', 0, '/', 31)
    so numeric segments compare as integers, not strings.
    """
    parts = _IF_SORT_RE.split(iface.name)
    return tuple(int(p) if p.isdigit() else p for p in parts)


# ── Dataclasses ─────────────────────────────────────────────────────────────

@dataclass(slots=True)
class Provider:
    name: str = ""
    asn: int | None = None


@dataclass(slots=True)
class PhysicalInterface:
    name: str = ""
    description: str = ""
    enabled: bool = True
    optic_type: str | None = None
    breakout_mode: str | None = None
    bandwidth: int | None = None
    lldp_disable: bool = False
    ipv4_address: str | None = None
    ipv6_address: str | None = None
    peer_name: str | None = None
    remote_interface: str | None = None
    interface_data: dict = field(default_factory=dict)
    logical_interface: str | None = None  # name of parent logical


@dataclass(slots=True)
class LogicalMember:
    """Physical interface as seen from a logical interface relationship."""
    name: str = ""
    enabled: bool = True
    lldp_disable: bool = False
    peer_name: str | None = None
    remote_interface: str | None = None


@dataclass(slots=True)
class LogicalInterface:
    name: str = ""
    description: str = ""
    enabled: bool = True
    interface_type: str | None = None
    role: str = ""
    ipv4_address: str | None = None
    ipv6_address: str | None = None
    igp_metric: int | None = None
    circuit_id: str | None = None
    vlan_id: int | None = None
    bfd: bool = False
    interface_data: dict = field(default_factory=dict)
    provider: Provider | None = None
    remote_device: str | None = None
    physical_interfaces: list[LogicalMember] = field(default_factory=list)


@dataclass(slots=True)
class BGPNeighbor:
    name: str = ""
    enabled: bool = True
    neighbor_address_v4: str | None = None
    neighbor_address_v6: str | None = None
    remote_asn: int | None = None
    session_type: str = ""
    filter_routes: bool = False
    maintenance: bool = False
    max_prefix_v4: int | None = None
    max_prefix_v6: int | None = None
    no_enforce_first_as: bool = False
    bgp_data: dict = field(default_factory=dict)
    provider: Provider | None = None
    logical_interface: str | None = None


@dataclass(slots=True)
class ASNPreference:
    name: str = ""
    enabled: bool = True
    asn_regex: str = ""
    peer_type: str = ""
    preference: str = ""
    notes: str | None = None
    provider: str | None = None


@dataclass(slots=True)
class PrefixPreference:
    name: str = ""
    enabled: bool = True
    policy_action: str = ""
    ipv4_cidr: str | None = None
    ipv6_cidr: str | None = None
    notes: str | None = None
    provider: str | None = None


@dataclass(slots=True)
class SitePrefix:
    prefix: str = ""
    role: str = ""
    name: str = ""


@dataclass(slots=True)
class Site:
    name: str = ""
    pop_code: str = ""
    flexvpn_asn: str | None = None
    anycast_v4: str | None = None
    anycast_v6: str | None = None
    dns_server_primary: str | None = None
    dns_server_secondary: str | None = None
    sflow_sample_rate: int | None = None
    sflow_polling_interval: int | None = None
    sflow_collector_ip: str | None = None
    sflow_collector_port: int | None = None
    prefixes: list[SitePrefix] = field(default_factory=list)


@dataclass(slots=True)
class NetworkType:
    name: str = ""
    network_data: dict = field(default_factory=dict)


@dataclass(slots=True)
class Role:
    name: str = ""
    role_data: dict = field(default_factory=dict)


@dataclass
class Device:
    """Top-level device model. No slots — supports @property for computed views."""
    name: str = ""
    hostname: str = ""
    status: str = ""
    sflow: bool = False
    management_gateway: str | None = None
    management_address: str | None = None
    device_data: dict = field(default_factory=dict)
    site: Site | None = None
    platform: str = ""
    model: str | None = None
    network_type: NetworkType | None = None
    role: Role | None = None
    physical_interfaces: list[PhysicalInterface] = field(default_factory=list)
    logical_interfaces: list[LogicalInterface] = field(default_factory=list)
    bgp_neighbors: list[BGPNeighbor] = field(default_factory=list)
    asn_preferences: list[ASNPreference] = field(default_factory=list)
    prefix_preferences: list[PrefixPreference] = field(default_factory=list)

    def __post_init__(self):
        self.physical_interfaces.sort(key=_interface_sort_key)
        self.logical_interfaces.sort(key=_interface_sort_key)

    @property
    def loopback0(self) -> LogicalInterface | None:
        """Find Loopback0 for router-id and BGP."""
        for lif in self.logical_interfaces:
            if lif.interface_type == "loopback" and lif.name.lower() == "loopback0":
                return lif
        return None

    @property
    def management_interface(self) -> PhysicalInterface | None:
        """Find the MgmtEth interface."""
        for p in self.physical_interfaces:
            if p.name.startswith("MgmtEth"):
                return p
        return None

    @property
    def internal_interfaces(self) -> list[LogicalInterface]:
        """Logical interfaces with role 'internal' (edge-pair crosslinks)."""
        return [lif for lif in self.logical_interfaces if lif.role == "internal"]

    @property
    def peering_interfaces(self) -> list[LogicalInterface]:
        """Logical interfaces with a peering role (ipt, pni, ppni, ixp)."""
        return [lif for lif in self.logical_interfaces if lif.role in PEERING_ROLES]

    @property
    def server_interfaces(self) -> list[PhysicalInterface]:
        """Physical interfaces connected to servers (CACHE/SRV markers)."""
        return [
            p for p in self.physical_interfaces
            if p.peer_name and any(m in p.peer_name.upper() for m in SERVER_MARKERS)
        ]

    @property
    def ibgp_sessions(self) -> list[BGPNeighbor]:
        """BGP neighbors from internal session model."""
        return [n for n in self.bgp_neighbors
                if n.session_type in ("hub", "ibgp_peer", "spoke", "route_reflector", "server")]

    @property
    def ebgp_sessions(self) -> list[BGPNeighbor]:
        """BGP neighbors from external session model."""
        return [n for n in self.bgp_neighbors
                if n.session_type in ("ip_transit", "pni")]
