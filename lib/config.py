"""Central configuration constants for the config rendering pipeline.

All magic numbers and domain constants live here so they're discoverable
and tunable from one place.
"""

from __future__ import annotations

# ── Interface classification ────────────────────────────────────────────────

PEERING_ROLES: frozenset[str] = frozenset({
    "peering_ipt", "peering_pni", "peering_ppni", "peering_ixp",
})

SERVER_MARKERS: tuple[str, ...] = ("CACHE", "SRV")

# ── Infrahub SDK fetch ──────────────────────────────────────────────────────

SDK_BATCH_CHUNK_SIZE: int = 50

# ── Rendering ───────────────────────────────────────────────────────────────

CONFIG_SECTION_WIDTH: int = 60

# ── Feature discovery ───────────────────────────────────────────────────────

UNPREFIXED_FEATURE_SORT_KEY: int = 9999

# ── Nornir runner ───────────────────────────────────────────────────────────

DEFAULT_NUM_WORKERS: int = 10

# ── Schema → template field maps ──────────────────────────────────────────
# Maps promoted schema attributes to the keys templates expect in host_data.
# Used by infrahub_client._normalize_network_type() and _normalize_bgp_data().

NETWORK_TYPE_FIELD_MAP: dict[str, str] = {
    "asn": "asn", "midtier_asn": "midtier_asn", "dns_domain": "dns_domain",
    "ntp_server_primary": "ntp_server_primary", "ntp_server_secondary": "ntp_server_secondary",
    "tacacs_key": "tacacs_key",
    "tacacs_server_primary": "tacacs_server_primary", "tacacs_server_secondary": "tacacs_server_secondary",
    "snmp_server": "snmp_server", "snmp_contact": "snmp_contact",
    "snmp_kentik_auth": "snmp_kentik_auth", "snmp_kentik_priv": "snmp_kentik_priv",
    "snmp_prtg_auth": "snmp_prtg_auth", "snmp_prtg_priv": "snmp_prtg_priv",
    "logging_server": "logging_server", "logging_port": "logging_port",
    "grpc_port": "grpc_port", "server_peer_asns": "server_peer_asns",
    "public_v4": "public_v4", "public_v6": "public_v6",
    "monitoring_snmp_range": "monitoring_snmp_range",
}

NETWORK_TYPE_BOOL_MAP: dict[str, str] = {}

BGP_FIELD_MAP: dict[str, str] = {
    "bgp_password": "password",
}

# ── Site POP codes (BGP community identifiers per site) ──────────────────
# Numeric portion of the BGP community identifier per site.

POP_CODES: dict[str, str] = {
    # USA
    "nyc1": "1001",
    "den1": "2001",
    "sfo1": "3001",
    "chi1": "1501",
    "dal1": "1801",
    "mia1": "1901",
    "sea1": "1101",
    "lax1": "1401",
    # Europe
    "lon1": "4001",
    "fra1": "4101",
    "ams1": "4201",
    "par1": "4301",
    # Asia-Pacific
    "tky1": "5001",
    "syd1": "6001",
    "sin1": "6101",
    "icn1": "5201",
    # South America
    "gru1": "7001",
    "scl1": "7101",
}
