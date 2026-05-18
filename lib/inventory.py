"""Custom Nornir inventory plugin — loads directly from Infrahub data.

Passes Device dataclass straight into host.data["device"].
No transformation layer — templates access the dataclass directly.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, TYPE_CHECKING

from lib.models import Device

if TYPE_CHECKING:
    from nornir.core.inventory import Inventory

logger = logging.getLogger(__name__)

# ── Group-level data extraction ─────────────────────────────────────────────
# Keys pulled from network_type.network_data into the network group.

NETWORK_GROUP_KEYS = (
    "asn", "midtier_asn", "dns_domain",
    "ntp_server_primary", "ntp_server_secondary",
    "logging_server", "logging_port",
    "snmp_server", "snmp_contact",
    "snmp_kentik_auth", "snmp_kentik_priv", "snmp_prtg_auth", "snmp_prtg_priv",
    "tacacs_key", "tacacs_server_primary", "tacacs_server_secondary",
    "kentik", "grpc_port", "server_peer_asns",
    "public_v4", "public_v6", "monitoring_snmp_range",
)

# Prefix role → site group key mapping (single-value keys).
# Each prefix role maps to a base key; _v4/_v6 suffix is appended by AF.
_PREFIX_ROLE_MAP = {
    "nailup": "nailup",
    "server": "server_listen_range",
}

# Prefix roles that produce list-valued keys (multiple prefixes per role).
_PREFIX_LIST_ROLES = {
    "bgp_originated": "bgp_networks",
}


def _build_network_group(device: Device) -> dict[str, Any]:
    """Extract network-type group data (asn, dns, ntp, etc.)."""
    nd = device.network_type.network_data if device.network_type else {}
    return {k: nd[k] for k in NETWORK_GROUP_KEYS if k in nd}


def _build_site_group(device: Device) -> tuple[str, dict[str, Any]]:
    """Derive site group data from site prefixes. Returns (group_name, group_data)."""
    site = device.site
    if not site:
        return "", {}
    data: dict = {"site": site.name, "pop_code": site.pop_code}
    if site.anycast_v4:
        data["anycast_v4"] = site.anycast_v4
    if site.anycast_v6:
        data["anycast_v6"] = site.anycast_v6
    if site.dns_server_primary:
        data["dns_server_primary"] = site.dns_server_primary
    if site.dns_server_secondary:
        data["dns_server_secondary"] = site.dns_server_secondary
    if site.sflow_sample_rate:
        data["sflow_sample_rate"] = site.sflow_sample_rate
    if site.sflow_polling_interval:
        data["sflow_polling_interval"] = site.sflow_polling_interval
    if site.sflow_collector_ip:
        data["sflow_collector_ip"] = site.sflow_collector_ip
    if site.sflow_collector_port:
        data["sflow_collector_port"] = site.sflow_collector_port
    if site.flexvpn_asn:
        data["asn"] = site.flexvpn_asn
    # Derive prefix-based keys from site.prefixes by role
    for pfx in site.prefixes:
        # Single-value roles (nailup, server)
        base_key = _PREFIX_ROLE_MAP.get(pfx.role)
        if base_key:
            suffix = "_v6" if ":" in pfx.prefix else "_v4"
            data[f"{base_key}{suffix}"] = pfx.prefix
            continue
        # List-value roles (bgp_originated)
        list_key = _PREFIX_LIST_ROLES.get(pfx.role)
        if list_key:
            suffix = "_v6" if ":" in pfx.prefix else "_v4"
            data.setdefault(f"{list_key}{suffix}", []).append(pfx.prefix)
    return site.name.upper(), data


def build_host_data(device: Device) -> dict[str, Any]:
    """Build the group-level template variables for a device.

    Merges network-type data (asn, ntp, etc.) and site data (pop_code,
    nailup prefixes, loopbacks) into a flat dict. This is the same data
    that Nornir hosts inherit from their groups.

    Used by both the Nornir inventory and the standalone render path.
    """
    data: dict = {}
    # Network-type group data
    data.update(_build_network_group(device))
    # Site group data
    _, site_data = _build_site_group(device)
    data.update(site_data)
    # Host identity
    data["name"] = device.name
    data["hostname"] = device.hostname
    return data


class InfrahubInventory:
    """Nornir inventory plugin that builds inventory from Infrahub data."""

    def __init__(
        self,
        url: str = "",
        token: str = "",
        branch: str = "main",
        network_type: str = "edge",
        json_file: str = "",
    ):
        self.url = url
        self.token = token
        self.branch = branch
        self.network_type = network_type
        self.json_file = json_file

    def load(self) -> Inventory:
        from nornir.core.inventory import (
            ConnectionOptions,
            Defaults,
            Group,
            Groups,
            Host,
            Hosts,
            Inventory,
            ParentGroups,
        )

        from lib.infrahub_client import fetch_devices_from_infrahub, load_devices_from_json

        if self.json_file:
            logger.info("Loading devices from JSON: %s", self.json_file)
            devices = load_devices_from_json(self.json_file)
        else:
            logger.info("Fetching devices from Infrahub: %s (branch=%s)", self.url, self.branch)
            try:
                devices = asyncio.run(fetch_devices_from_infrahub(
                    url=self.url,
                    token=self.token,
                    branch=self.branch,
                    network_type=self.network_type,
                ))
            except ConnectionError as exc:
                raise ConnectionError(
                    f"Cannot connect to Infrahub at {self.url}: {exc}"
                ) from exc
            except Exception as exc:
                raise RuntimeError(
                    f"Failed to fetch devices from Infrahub: {exc}"
                ) from exc

        logger.info("Building inventory for %d devices", len(devices))
        groups, hosts = self._build_inventory(devices)
        defaults = Defaults(
            connection_options={
                "napalm": ConnectionOptions(extras={"optional_args": {"transport": "ssh"}}),
                "netmiko": ConnectionOptions(extras={"device_type": "cisco_xr"}),
            }
        )
        return Inventory(hosts=hosts, groups=groups, defaults=defaults)

    def _build_inventory(self, devices: list[Device]):
        """Single-pass construction of groups and hosts.

        host.data contains only {"device": <Device dataclass>}.
        Templates access the Device directly — no intermediate transform.
        """
        from nornir.core.inventory import Group, Groups, Host, Hosts, ParentGroups

        groups_dict: dict[str, Group] = {}
        hosts_dict: dict[str, Host] = {}
        all_name = f"all_{self.network_type}"

        for device in devices:
            # ── Groups (deduplicated) ──
            if all_name not in groups_dict and device.network_type:
                ng = _build_network_group(device)
                groups_dict[all_name] = Group(name=all_name, data=ng)

            if device.site and device.site.name:
                code = device.site.name.upper()
                if code not in groups_dict:
                    _, site_data = _build_site_group(device)
                    parent = ParentGroups([groups_dict[all_name]]) if all_name in groups_dict else ParentGroups()
                    groups_dict[code] = Group(name=code, data=site_data, groups=parent)

            if device.platform and device.platform not in groups_dict:
                groups_dict[device.platform] = Group(name=device.platform)
            if device.model and device.model not in groups_dict:
                groups_dict[device.model] = Group(name=device.model)

            # ── Host ──
            group_names = [all_name]
            if device.site and device.site.name:
                group_names.append(device.site.name.upper())
            if device.platform:
                group_names.append(device.platform)
            if device.model:
                group_names.append(device.model)

            hosts_dict[device.name] = Host(
                name=device.name,
                hostname=device.hostname,
                data={"device": device},
                groups=ParentGroups([groups_dict[g] for g in group_names if g in groups_dict]),
            )

            # Collect Loopback0 IPs into the site group (group exists from above)
            if device.site and device.site.name:
                lo0 = device.loopback0
                if lo0:
                    gd = groups_dict[device.site.name.upper()].data
                    if lo0.ipv4_address:
                        gd.setdefault("site_router_loopbacks_v4", []).append(
                            lo0.ipv4_address.split("/")[0])
                    if lo0.ipv6_address:
                        gd.setdefault("site_router_loopbacks_v6", []).append(
                            lo0.ipv6_address.split("/")[0])

        return Groups(groups_dict), Hosts(hosts_dict)
