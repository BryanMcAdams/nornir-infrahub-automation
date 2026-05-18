"""Infrahub Python Transform — renders device configuration as an artifact.

Receives a single device from the DeviceConfig GraphQL query, normalizes
it through the same pipeline as the CLI (infrahub_client -> models -> render),
and returns the rendered configuration text.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from infrahub_sdk.transforms import InfrahubTransform

# Ensure the repo root is on sys.path so lib imports work..
# Infrahub may cache stale lib.* modules from prior repo versions,
# so we evict any cached lib.* before importing our own.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Infrahub's transform runner keeps a long-lived Python process and caches
# modules across git syncs.  When the repo updates (new commit pulled),
# lib.* modules from the OLD checkout stay in sys.modules and shadow the
# new code.  importlib.reload() doesn't help because it can't resolve
# cross-module dependency order.  Evicting all lib.* forces a clean import.
_stale = [k for k in sys.modules if k == "lib" or k.startswith("lib.")]
for k in _stale:
    del sys.modules[k]

from lib.infrahub_client import (  # noqa: E402
    _ixp_filter_device_ids,
    _json_rel,
    _json_rels,
    _json_val,
    _normalize_device,
    normalize_ixp_peer,
)
from lib.inventory import build_host_data  # noqa: E402
from lib.render import render_device_standalone  # noqa: E402


def _normalize_ixp_peers(ixp_edges: list[dict], device_id: str = "") -> list:
    """Convert IXP peer query results into BGPNeighbor entries."""
    peers = []
    for ixp_edge in ixp_edges:
        ixp_node = ixp_edge.get("node", {})
        ixp_filter_ids = _ixp_filter_device_ids(ixp_node, rels=None)
        for peer_edge in _json_rels(ixp_node, "peers"):
            nbr = normalize_ixp_peer(
                peer_edge, ixp_node, _json_val, _json_rel,
                device_id=device_id, filter_ids=ixp_filter_ids,
            )
            if nbr is not None:
                peers.append(nbr)
    return peers


class Transform(InfrahubTransform):
    """Render a full device configuration from Infrahub data."""

    query = "device_config"

    async def transform(self, data: dict) -> str:
        # Extract the single device from query result
        device_edges = data.get("NetworkDevice", {}).get("edges", [])
        if not device_edges:
            raise ValueError("No device returned by query")

        dev_node = device_edges[0]["node"]

        # Merge all BGP session types into a single list.
        # Inject session_type directly into each node dict since the JSON
        # path doesn't have node IDs for the override-by-ID mechanism.
        bgp_nodes = []

        for session_rel in ("ibgp_sessions", "ebgp_sessions"):
            for node in _json_rels(dev_node, session_rel):
                bgp_nodes.append(node)

        # Extract routing policy data
        asn_pref_nodes = [
            e["node"] for e in data.get("NetworkASNPreference", {}).get("edges", [])
        ]
        prefix_pref_nodes = [
            e["node"] for e in data.get("NetworkPrefixPreference", {}).get("edges", [])
        ]

        # Normalize device using existing JSON accessors
        device = _normalize_device(
            dev_node,
            _json_val,
            _json_rel,
            _json_rels,
            bgp_nodes=bgp_nodes,
            asn_pref_nodes=asn_pref_nodes,
            prefix_pref_nodes=prefix_pref_nodes,
        )

        # Append IXP peers
        ixp_edges = data.get("NetworkIXP", {}).get("edges", [])
        if ixp_edges:
            dev_id = dev_node.get("id", "")
            device.bgp_neighbors.extend(_normalize_ixp_peers(ixp_edges, device_id=dev_id))

        # Build host-level template variables (asn, nailup_v4, pop_code, etc.)
        host_data = build_host_data(device)

        # Render configuration
        return render_device_standalone(device, host_data)
