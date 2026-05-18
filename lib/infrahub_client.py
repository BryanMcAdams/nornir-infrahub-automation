"""Infrahub data fetching — SDK objects for live, JSON for offline.

Both paths produce the same list[Device] dataclasses via a single
normalization function parameterized by accessor callables.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from lib.config import SDK_BATCH_CHUNK_SIZE
from lib.models import (
    ASNPreference,
    BGPNeighbor,
    Device,
    LogicalInterface,
    LogicalMember,
    NetworkType,
    PhysicalInterface,
    PrefixPreference,
    Provider,
    Role,
    Site,
    SitePrefix,
)

logger = logging.getLogger(__name__)


# ── Accessor protocols ───────────────────────────────────────────────────────
# An "accessor" extracts a value from either a raw GraphQL dict or an SDK node.
# This lets one normalization function handle both sources.

def _json_val(node: dict | None, field: str, default: Any = None) -> Any:
    """Extract .value from a raw GraphQL {value: X} dict field."""
    if node is None:
        return default
    f = node.get(field)
    if f is None:
        return default
    if isinstance(f, dict):
        v = f.get("value")
        return v if v is not None else default
    return default


def _json_rel(node: dict | None, field: str) -> dict | None:
    """Get related node dict from a GraphQL single-relationship."""
    if node is None:
        return None
    f = node.get(field)
    if not f or not isinstance(f, dict):
        return None
    return f.get("node")


def _json_rels(node: dict | None, field: str) -> list[dict]:
    """Get list of related node dicts from a GraphQL many-relationship."""
    if node is None:
        return []
    f = node.get(field)
    if not f or not isinstance(f, dict):
        return []
    return [e["node"] for e in f.get("edges", [])]


def _sdk_val(node: Any, field: str, default: Any = None) -> Any:
    """Extract .value from an SDK InfrahubNode attribute.

    IPHost fields return IPv4Interface/IPv6Interface objects — convert to str
    so the rest of the pipeline always sees plain strings.
    """
    if node is None:
        return default
    prop = getattr(node, field, None)
    if prop is None:
        return default
    val = getattr(prop, "value", None)
    if val is None:
        return default
    # SDK IPHost attrs return ipaddress objects; normalize to strings
    if hasattr(val, "compressed"):
        return str(val)
    return val


def _sdk_rel(node: Any, field: str) -> Any | None:
    """Get peer node from an SDK single-relationship."""
    if node is None:
        return None
    rel = getattr(node, field, None)
    if rel is None:
        return None
    try:
        return getattr(rel, "peer", None)
    except (ValueError, AttributeError):
        logger.warning("SDK rel lookup failed: %s.%s", type(node).__name__, field)
        return None


def _sdk_rels(node: Any, field: str) -> list[Any]:
    """Get peer list from an SDK many-relationship."""
    if node is None:
        return []
    rel = getattr(node, field, None)
    if rel is None:
        return []
    try:
        return getattr(rel, "peers", None) or []
    except (ValueError, AttributeError):
        logger.warning("SDK rels lookup failed: %s.%s", type(node).__name__, field)
        return []


# Type alias for accessor functions
ValFn = Callable[..., Any]
RelFn = Callable[..., Any]
RelsFn = Callable[..., list]


# ── Unified normalization ────────────────────────────────────────────────────

def _normalize_provider(node, val: ValFn) -> Provider | None:
    if node is None:
        return None
    return Provider(
        name=val(node, "name", ""),
        asn=val(node, "asn"),
    )


def _normalize_physical(node, val: ValFn, rel: RelFn) -> PhysicalInterface | None:
    breakout_mode = val(node, "breakout_mode")
    bandwidth_raw = val(node, "bandwidth")
    bandwidth = int(bandwidth_raw) if bandwidth_raw else None
    if breakout_mode:
        return None
    li_node = rel(node, "logical_interface")
    return PhysicalInterface(
        name=val(node, "name", ""),
        description=val(node, "description", ""),
        enabled=val(node, "enabled", True),
        optic_type=val(node, "optic_type"),
        breakout_mode=breakout_mode,
        bandwidth=bandwidth,
        lldp_disable=val(node, "lldp_disable", False),
        ipv4_address=val(node, "ipv4_address"),
        ipv6_address=val(node, "ipv6_address"),
        peer_name=val(node, "peer_name"),
        remote_interface=val(node, "remote_interface"),
        interface_data=val(node, "interface_data") or {},
        logical_interface=val(li_node, "name") if li_node else None,
    )


_SPEED_PREFIX = {
    100000: "HundredGigE",
    200000: "TwoHundredGigE",
}


def _downshift_name(name: str, bandwidth) -> str:
    """Rename interface if bandwidth indicates a speed downshift."""
    if not bandwidth:
        return name
    bw = int(bandwidth) if not isinstance(bandwidth, int) else bandwidth
    prefix = _SPEED_PREFIX.get(bw)
    if not prefix and name.startswith("FourHundredGigE"):
        return name
    if prefix and name.startswith("FourHundredGigE"):
        return name.replace("FourHundredGigE", prefix, 1)
    return name


def _normalize_logical(
    node, val: ValFn, rel: RelFn, rels: RelsFn,
    member_nodes: list | None = None,
) -> LogicalInterface:
    provider_node = rel(node, "provider")
    remote_dev_node = rel(node, "remote_device")
    members = member_nodes if member_nodes is not None else rels(node, "physical_interfaces")
    return LogicalInterface(
        name=val(node, "name", ""),
        description=val(node, "description", ""),
        enabled=val(node, "enabled", True),
        interface_type=val(node, "interface_type"),
        role=val(node, "role", ""),
        ipv4_address=val(node, "ipv4_address"),
        ipv6_address=val(node, "ipv6_address"),
        igp_metric=val(node, "igp_metric"),
        circuit_id=val(node, "circuit_id"),
        vlan_id=val(node, "vlan_id"),
        bfd=val(node, "bfd", False),
        interface_data=val(node, "interface_data") or {},
        provider=_normalize_provider(provider_node, val),
        remote_device=val(remote_dev_node, "name") if remote_dev_node else None,
        physical_interfaces=[
            LogicalMember(
                name=_downshift_name(val(m, "name", ""), val(m, "bandwidth")),
                enabled=val(m, "enabled", True),
                lldp_disable=val(m, "lldp_disable", False),
                peer_name=val(m, "peer_name"),
                remote_interface=val(m, "remote_interface"),
            )
            for m in members
        ],
    )


def _normalize_bgp_data(node, val: ValFn) -> dict:
    """Reconstruct bgp_data dict from promoted fields + any existing bgp_data."""
    from lib.config import BGP_FIELD_MAP

    bd = val(node, "bgp_data") or {}
    if not isinstance(bd, dict):
        bd = {}
    for attr, key in BGP_FIELD_MAP.items():
        v = val(node, attr)
        if v is not None and key not in bd:
            bd[key] = v
    return bd


def _normalize_bgp(node, val: ValFn, rel: RelFn, bgp_type_overrides: dict | None = None) -> BGPNeighbor:
    provider_node = rel(node, "provider")
    li_node = rel(node, "logical_interface")
    # Use override from typed BGP node, fall back to node's own session_type attr
    node_id = getattr(node, "id", None)
    override = (bgp_type_overrides or {}).get(node_id) if node_id else None
    session_type = override or val(node, "session_type", "")
    if session_type == "pni" and val(node, "orphan_peering", False):
        session_type = "pni_orphan"
    return BGPNeighbor(
        name=val(node, "name", ""),
        enabled=val(node, "enabled", True),
        neighbor_address_v4=_normalize_host_mask(val(node, "neighbor_address_v4")),
        neighbor_address_v6=_normalize_host_mask(val(node, "neighbor_address_v6")),
        remote_asn=val(node, "remote_asn"),
        session_type=session_type,
        filter_routes=val(node, "filter_routes", False),
        maintenance=val(node, "maintenance", False),
        max_prefix_v4=val(node, "max_prefix_v4"),
        max_prefix_v6=val(node, "max_prefix_v6"),
        no_enforce_first_as=val(node, "no_enforce_first_as", False),
        bgp_data=_normalize_bgp_data(node, val),
        provider=_normalize_provider(provider_node, val),
        logical_interface=val(li_node, "name") if li_node else None,
    )


def _ixp_filter_device_ids(ixp_node, rels: RelsFn | None) -> set[str]:
    """Extract device IDs from an IXP's filter_devices relationship."""
    if rels is not None:
        return {
            getattr(d, "id", "") or ""
            for d in rels(ixp_node, "filter_devices")
        }
    if isinstance(ixp_node, dict):
        return {
            edge.get("node", {}).get("id", "")
            for edge in ixp_node.get("filter_devices", {}).get("edges", [])
        }
    return set()


def normalize_ixp_peer(
    peer_node, ixp_node, val: ValFn, rel: RelFn,
    *, device_id: str = "", filter_ids: set[str] | None = None,
    rels: RelsFn | None = None,
) -> BGPNeighbor | None:
    """Normalize a single IXP peer into a BGPNeighbor.

    Shared by both the JSON transform path and the SDK live-fetch path.
    Pass pre-computed filter_ids to avoid rebuilding per peer.
    """
    is_enabled = val(peer_node, "enabled", True)
    is_route_server = val(peer_node, "route_server", False)
    provider_node = rel(peer_node, "provider")
    if filter_ids is None:
        filter_ids = _ixp_filter_device_ids(ixp_node, rels)
    ixp_filter = device_id in filter_ids if device_id and filter_ids else False
    peer_filter = val(peer_node, "filter_routes", False)
    return BGPNeighbor(
        name=val(peer_node, "name", ""),
        enabled=is_enabled,
        neighbor_address_v4=val(peer_node, "address_v4"),
        neighbor_address_v6=val(peer_node, "address_v6"),
        remote_asn=val(peer_node, "remote_asn"),
        session_type="route_server" if is_route_server else "ixp",
        filter_routes=ixp_filter or peer_filter,
        max_prefix_v4=val(peer_node, "max_routes_v4"),
        max_prefix_v6=val(peer_node, "max_routes_v6"),
        no_enforce_first_as=is_route_server,
        bgp_data={
            "password": val(peer_node, "password"),
            "ixp_name": val(ixp_node, "name", ""),
            "ixp_subnet_v4": val(ixp_node, "peering_subnet_v4"),
            "ixp_subnet_v6": val(ixp_node, "peering_subnet_v6"),
        },
        provider=_normalize_provider(provider_node, val) if provider_node else None,
    )


import re as _re

_ASN_RE = _re.compile(r"^\d+(\.\d+)?$")


def _validate_asn(val) -> str | None:
    """Validate ASN is in expected format (plain integer or dot notation)."""
    if val is None:
        return None
    s = str(val).strip()
    if not _ASN_RE.match(s):
        logger.warning("Invalid flexvpn_asn value: %r — ignoring", val)
        return None
    return s


def _normalize_host_mask(ip_val) -> str | None:
    """Strip /32 or /128 from IPHost values so templates get bare IPs."""
    if ip_val is None:
        return None
    s = str(ip_val)
    if s.endswith("/32") or s.endswith("/128"):
        return s.rsplit("/", 1)[0]
    return s


def _normalize_network_type(nt_node, val: ValFn) -> NetworkType:
    """Build NetworkType with network_data dict from promoted attributes."""
    from lib.config import NETWORK_TYPE_BOOL_MAP, NETWORK_TYPE_FIELD_MAP

    # Reconstruct network_data from promoted fields for template compatibility
    nd: dict = {}
    for attr, key in NETWORK_TYPE_FIELD_MAP.items():
        v = val(nt_node, attr)
        if v is not None and key not in nd:
            nd[key] = v
    for attr, key in NETWORK_TYPE_BOOL_MAP.items():
        v = val(nt_node, attr)
        if v is not None and key not in nd:
            nd[key] = v
    # Reconstruct kentik dict from expanded fields (strip host masks)
    kp4 = val(nt_node, "kentik_peer_v4")
    kp6 = val(nt_node, "kentik_peer_v6")
    kpw = val(nt_node, "kentik_bgp_password")
    if (kp4 or kp6 or kpw) and "kentik" not in nd:
        nd["kentik"] = {}
        if kp4: nd["kentik"]["peer_v4"] = _normalize_host_mask(kp4)
        if kp6: nd["kentik"]["peer_v6"] = _normalize_host_mask(kp6)
        if kpw: nd["kentik"]["password"] = kpw
    return NetworkType(name=val(nt_node, "name", ""), network_data=nd)



def _normalize_prefix(node, val: ValFn) -> SitePrefix:
    """Normalize a Prefix node into a SitePrefix dataclass."""
    prefix_val = val(node, "prefix", "")
    return SitePrefix(
        prefix=str(prefix_val),
        role=val(node, "role", ""),
        name=val(node, "name", ""),
    )


def _sanitize_config_value(s: str, strip_quotes: bool = False) -> str:
    """Strip characters that can break IOS-XR config syntax or inject new lines."""
    s = s.replace("\n", "").replace("\r", "").replace("!", "")
    if strip_quotes:
        s = s.replace("'", "")
    return s


def _normalize_asn_preference(node, val: ValFn, rel: RelFn) -> ASNPreference:
    provider_node = rel(node, "provider")
    raw_regex = val(node, "asn_regex", "")
    return ASNPreference(
        name=val(node, "name", ""),
        enabled=val(node, "enabled", True),
        asn_regex=_sanitize_config_value(raw_regex, strip_quotes=True) if raw_regex else "",
        peer_type=val(node, "peer_type", ""),
        preference=val(node, "preference", ""),
        notes=val(node, "notes"),
        provider=val(provider_node, "name") if provider_node else None,
    )


def _normalize_prefix_preference(node, val: ValFn, rel: RelFn) -> PrefixPreference:
    provider_node = rel(node, "provider")
    ipv4 = val(node, "ipv4_cidr")
    ipv6 = val(node, "ipv6_cidr")
    return PrefixPreference(
        name=val(node, "name", ""),
        enabled=val(node, "enabled", True),
        policy_action=val(node, "policy_action", ""),
        ipv4_cidr=_sanitize_config_value(str(ipv4)) if ipv4 is not None else None,
        ipv6_cidr=_sanitize_config_value(str(ipv6)) if ipv6 is not None else None,
        notes=val(node, "notes"),
        provider=val(provider_node, "name") if provider_node else None,
    )


def _normalize_device(
    dev_node,
    val: ValFn,
    rel: RelFn,
    rels: RelsFn,
    physical_nodes: list | None = None,
    logical_nodes: list | None = None,
    bgp_nodes: list | None = None,
    bgp_type_overrides: dict | None = None,
    site_prefixes: list[SitePrefix] | None = None,
    phys_by_logical: dict[str, list] | None = None,
    asn_pref_nodes: list | None = None,
    prefix_pref_nodes: list | None = None,
) -> Device:
    """Normalize a device from any source into a Device dataclass.

    physical_nodes/logical_nodes/bgp_nodes override relationship traversal
    when data is pre-fetched in bulk (SDK batch path).
    site_prefixes overrides prefix fetching when pre-fetched in bulk.
    phys_by_logical maps logical interface ID -> physical member nodes
    (SDK bulk path: logical->physical traversal doesn't resolve).
    """
    site_node = rel(dev_node, "site")
    platform_node = rel(dev_node, "platform")
    model_node = rel(dev_node, "model")
    nt_node = rel(dev_node, "network_type")
    role_node = rel(dev_node, "role")
    mgmt_addr_node = rel(dev_node, "management_address")

    dev_name = val(dev_node, "name", "<unknown>")
    if not role_node:
        raise ValueError(f"{dev_name}: missing 'role' relationship — cannot render config")
    if not platform_node:
        raise ValueError(f"{dev_name}: missing 'platform' relationship — cannot render config")

    phys_list = physical_nodes if physical_nodes is not None else rels(dev_node, "physical_interfaces")
    logi_list = logical_nodes if logical_nodes is not None else rels(dev_node, "logical_interfaces")
    bgp_list = bgp_nodes if bgp_nodes is not None else rels(dev_node, "bgp_neighbors")

    # Build site with prefixes
    site = None
    if site_node:
        prefixes = site_prefixes if site_prefixes is not None else [
            _normalize_prefix(p, val) for p in rels(site_node, "prefixes")
        ]
        ac4 = val(site_node, "anycast_v4")
        ac6 = val(site_node, "anycast_v6")
        site = Site(
            name=val(site_node, "name", ""),
            pop_code=val(site_node, "pop_code", ""),
            flexvpn_asn=_validate_asn(val(site_node, "flexvpn_asn")),
            anycast_v4=str(ac4) if ac4 is not None else None,
            anycast_v6=str(ac6) if ac6 is not None else None,
            dns_server_primary=_normalize_host_mask(val(site_node, "dns_server_primary")),
            dns_server_secondary=_normalize_host_mask(val(site_node, "dns_server_secondary")),
            sflow_sample_rate=val(site_node, "sflow_sample_rate"),
            sflow_polling_interval=val(site_node, "sflow_polling_interval"),
            sflow_collector_ip=val(site_node, "sflow_collector_ip"),
            sflow_collector_port=val(site_node, "sflow_collector_port"),
            prefixes=prefixes,
        )

    _pbl = phys_by_logical or {}

    def _logical_id(node):
        """Extract ID from either a dict (JSON path) or SDK node."""
        if isinstance(node, dict):
            return node.get("id")
        return getattr(node, "id", None)

    return Device(
        name=val(dev_node, "name", ""),
        hostname=val(dev_node, "hostname", ""),
        status=val(dev_node, "status", ""),
        sflow=val(role_node, "sflow", False) if role_node else False,
        management_gateway=val(dev_node, "management_gateway"),
        management_address=val(mgmt_addr_node, "address") if mgmt_addr_node else None,
        device_data={},
        site=site,
        platform=val(platform_node, "name", "") if platform_node else "",
        model=val(model_node, "model_number") or val(model_node, "name") if model_node else None,
        network_type=_normalize_network_type(nt_node, val) if nt_node else None,
        role=Role(
            name=val(role_node, "name", ""),
            role_data=val(role_node, "role_data") or {},
        ) if role_node else None,
        physical_interfaces=[n for p in phys_list if (n := _normalize_physical(p, val, rel)) is not None],
        logical_interfaces=[
            _normalize_logical(logi, val, rel, rels, member_nodes=_pbl.get(_logical_id(logi)))
            for logi in logi_list
        ],
        bgp_neighbors=[_normalize_bgp(b, val, rel, bgp_type_overrides) for b in bgp_list],
        asn_preferences=[
            _normalize_asn_preference(n, val, rel)
            for n in (asn_pref_nodes or [])
        ],
        prefix_preferences=[
            _normalize_prefix_preference(n, val, rel)
            for n in (prefix_pref_nodes or [])
        ],
    )


# ── JSON loading ─────────────────────────────────────────────────────────────

def load_devices_from_json(json_path: str | Path) -> list[Device]:
    """Load and normalize devices from a saved GraphQL JSON result file."""
    path = Path(json_path)
    if not path.exists():
        raise FileNotFoundError(f"JSON data file not found: {path}")
    with open(path) as f:
        result = json.load(f)
    if "NetworkDevice" not in result or "edges" not in result.get("NetworkDevice", {}):
        raise ValueError(f"Invalid JSON structure in {path}: expected top-level 'NetworkDevice.edges'")
    all_asn_prefs = [e["node"] for e in result.get("NetworkASNPreference", {}).get("edges", [])]
    all_prefix_prefs = [e["node"] for e in result.get("NetworkPrefixPreference", {}).get("edges", [])]

    def _prefs_for_device(pref_nodes: list, dev_id: str) -> list:
        if not dev_id:
            return pref_nodes
        matched = [n for n in pref_nodes if (_json_rel(n, "device") or {}).get("id") == dev_id]
        return matched if matched else pref_nodes

    return [
        _normalize_device(
            e["node"], _json_val, _json_rel, _json_rels,
            asn_pref_nodes=_prefs_for_device(all_asn_prefs, e["node"].get("id", "")),
            prefix_pref_nodes=_prefs_for_device(all_prefix_prefs, e["node"].get("id", "")),
        )
        for e in result["NetworkDevice"]["edges"]
    ]


# ── Live Infrahub fetch via SDK ──────────────────────────────────────────────

async def fetch_devices_from_infrahub(
    url: str,
    token: str,
    branch: str = "main",
    network_type: str = "edge",
) -> list[Device]:
    """Query Infrahub via SDK with batched relationship queries."""
    from infrahub_sdk import InfrahubClient
    from infrahub_sdk.config import Config

    config = Config(address=url, api_token=token, timeout=120)
    client = InfrahubClient(config=config)

    # Fetch all devices of this network type (filters() supports **kwargs)
    logger.info("Fetching %s devices from Infrahub branch=%s", network_type, branch)
    devices = await client.filters(
        kind="NetworkDevice",
        branch=branch,
        network_type__name__value=network_type,
        prefetch_relationships=True,
        populate_store=True,
    )

    if not devices:
        logger.warning("No devices found for network_type=%s branch=%s", network_type, branch)
        return []

    logger.info("Found %d devices, fetching interfaces and BGP neighbors", len(devices))

    # Collect all device IDs for bulk relationship queries
    device_ids = [dev.id for dev in devices]

    # Batch-fetch all related objects, chunked to avoid query limits
    chunk_size = SDK_BATCH_CHUNK_SIZE
    all_physical: list = []
    all_logical: list = []
    all_bgp: list = []
    # Track session_type overrides by node id for typed BGP nodes
    _bgp_type_overrides: dict[str, str] = {}

    # BGP session types to query — each maps to a session_type string
    # so templates can still filter by device.bgp_neighbors[].session_type.
    _BGP_KINDS = [
        ("NetworkBGPExternalSession", None),  # has session_type attr (ip_transit/pni)
        ("NetworkBGPInternalSession", None),  # has session_type attr (ibgp_peer/server/etc.)
    ]

    for i in range(0, len(device_ids), chunk_size):
        chunk = device_ids[i : i + chunk_size]
        phys, logi = await asyncio.gather(
            client.filters(
                kind="NetworkPhysicalInterface",
                branch=branch,
                device__ids=chunk,
                prefetch_relationships=True,
            ),
            client.filters(
                kind="NetworkLogicalInterface",
                branch=branch,
                device__ids=chunk,
                prefetch_relationships=True,
            ),
        )
        all_physical.extend(phys)
        all_logical.extend(logi)

        # Fetch all 3 BGP session types in parallel
        bgp_results = await asyncio.gather(
            *[
                client.filters(
                    kind=kind,
                    branch=branch,
                    device__ids=chunk,
                    prefetch_relationships=True,
                )
                for kind, _ in _BGP_KINDS
            ]
        )
        for nodes, (kind, default_type) in zip(bgp_results, _BGP_KINDS):
            for node in nodes:
                if default_type:
                    _bgp_type_overrides[node.id] = default_type
                all_bgp.append(node)

    # Fetch routing policy data (ASN + Prefix preferences) in one parallel call
    all_asn_prefs, all_prefix_prefs = await asyncio.gather(
        client.filters(
            kind="NetworkASNPreference",
            branch=branch,
            device__ids=device_ids,
            prefetch_relationships=True,
        ),
        client.filters(
            kind="NetworkPrefixPreference",
            branch=branch,
            device__ids=device_ids,
            prefetch_relationships=True,
        ),
    )
    logger.info("Fetched %d ASN prefs, %d prefix prefs", len(all_asn_prefs), len(all_prefix_prefs))

    asn_prefs_by_device: dict[str, list] = defaultdict(list)
    for ap in all_asn_prefs:
        dev_peer = _sdk_rel(ap, "device")
        if dev_peer:
            asn_prefs_by_device[dev_peer.id].append(ap)

    prefix_prefs_by_device: dict[str, list] = defaultdict(list)
    for pp in all_prefix_prefs:
        dev_peer = _sdk_rel(pp, "device")
        if dev_peer:
            prefix_prefs_by_device[dev_peer.id].append(pp)

    # Group by device ID, and build logical->physical member mapping
    phys_by_device: dict[str, list] = defaultdict(list)
    phys_by_logical: dict[str, list] = defaultdict(list)
    for p in all_physical:
        dev_peer = _sdk_rel(p, "device")
        if dev_peer:
            phys_by_device[dev_peer.id].append(p)
        li_peer = _sdk_rel(p, "logical_interface")
        if li_peer:
            phys_by_logical[li_peer.id].append(p)

    logi_by_device: dict[str, list] = defaultdict(list)
    for logi in all_logical:
        dev_peer = _sdk_rel(logi, "device")
        if dev_peer:
            logi_by_device[dev_peer.id].append(logi)

    bgp_by_device: dict[str, list] = defaultdict(list)
    for b in all_bgp:
        dev_peer = _sdk_rel(b, "device")
        if dev_peer:
            bgp_by_device[dev_peer.id].append(b)

    # ── Fetch IXP peers for these devices ──────────────────────────────────
    # IXP peers are children of NetworkIXP, not Device.  We query IXPs
    # linked to our devices via the ixp__device relationship, then walk
    # each IXP's peers and convert them to BGPNeighbor entries.
    ixp_peers_by_device: dict[str, list[BGPNeighbor]] = defaultdict(list)
    try:
        all_ixps = await client.filters(
            kind="NetworkIXP",
            branch=branch,
            devices__ids=device_ids,
            prefetch_relationships=True,
            populate_store=True,
        )
        logger.info("Found %d IXPs linked to these devices", len(all_ixps))

        for ixp in all_ixps:
            # Which device IDs are linked to this IXP?
            ixp_device_peers = _sdk_rels(ixp, "devices")
            ixp_device_ids = {
                dp.id for dp in ixp_device_peers if dp and hasattr(dp, "id")
            }

            # Fetch IXP peers (component children of this IXP)
            ixp_peer_nodes = await client.filters(
                kind="NetworkIXPPeer",
                branch=branch,
                ixp__ids=[ixp.id],
                prefetch_relationships=True,
            )

            target_device_ids = ixp_device_ids & {d.id for d in devices}
            ixp_filter_ids = _ixp_filter_device_ids(ixp, _sdk_rels)
            for did in target_device_ids:
                for peer_node in ixp_peer_nodes:
                    nbr = normalize_ixp_peer(
                        peer_node, ixp, _sdk_val, _sdk_rel,
                        device_id=did, filter_ids=ixp_filter_ids,
                    )
                    if nbr is not None:
                        ixp_peers_by_device[did].append(nbr)

        logger.info(
            "Normalized %d IXP peers across %d devices",
            sum(len(v) for v in ixp_peers_by_device.values()),
            len(ixp_peers_by_device),
        )
    except Exception as exc:
        raise RuntimeError(f"IXP peer fetch failed — refusing to render without peers: {exc}") from exc

    # Fetch prefixes per site — collect unique site IDs across all devices
    site_ids: set[str] = set()
    for dev in devices:
        site_peer = _sdk_rel(dev, "site")
        if site_peer:
            site_ids.add(site_peer.id)

    prefixes_by_site: dict[str, list[SitePrefix]] = defaultdict(list)
    if site_ids:
        all_prefixes = await client.filters(
            kind="NetworkPrefix",
            branch=branch,
            site__ids=list(site_ids),
            prefetch_relationships=True,
        )
        for pfx in all_prefixes:
            site_peer = _sdk_rel(pfx, "site")
            if site_peer:
                prefixes_by_site[site_peer.id].append(
                    _normalize_prefix(pfx, _sdk_val)
                )
        logger.info("Fetched %d prefixes for %d sites", len(all_prefixes), len(site_ids))

    # Normalize using SDK accessors + pre-fetched relationship data
    logger.info(
        "Fetched %d physical, %d logical, %d BGP — normalizing",
        len(all_physical), len(all_logical), len(all_bgp),
    )

    def _site_prefixes_for(dev):
        site_peer = _sdk_rel(dev, "site")
        return prefixes_by_site.get(site_peer.id, []) if site_peer else []

    result = []
    for dev in devices:
        device = _normalize_device(
            dev, _sdk_val, _sdk_rel, _sdk_rels,
            physical_nodes=phys_by_device.get(dev.id, []),
            logical_nodes=logi_by_device.get(dev.id, []),
            bgp_nodes=bgp_by_device.get(dev.id, []),
            bgp_type_overrides=_bgp_type_overrides,
            site_prefixes=_site_prefixes_for(dev),
            phys_by_logical=phys_by_logical,
            asn_pref_nodes=asn_prefs_by_device.get(dev.id, []),
            prefix_pref_nodes=prefix_prefs_by_device.get(dev.id, []),
        )
        # Append IXP peers (already normalized as BGPNeighbor)
        ixp_nbrs = ixp_peers_by_device.get(dev.id, [])
        if ixp_nbrs:
            device.bgp_neighbors.extend(ixp_nbrs)
            logger.info("  %s: added %d IXP peers", device.name, len(ixp_nbrs))
        result.append(device)
    logger.info("Normalized %d devices", len(result))
    return result
