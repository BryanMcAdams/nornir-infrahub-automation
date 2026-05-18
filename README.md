# Nornir Infrahub Automation

A second-generation Nornir config generation framework that sources device data from **Infrahub** (a network source-of-truth with GraphQL API). Uses Python dataclasses as typed data contracts between Infrahub and Jinja2 templates.

## Architecture

```
Infrahub (GraphQL API)          JSON export (offline mode)
        │                              │
        ▼                              ▼
    infrahub_client.py ─── normalize ──→ Device dataclasses
                                              │
                                              ▼
                                     InfrahubInventory (Nornir plugin)
                                              │
                                              ▼
                                    render.py → Jinja2 templates → .cfg files
```

### Key Differences from Traditional YAML Inventory

| Aspect | Traditional | This Project |
|--------|-------------|--------------|
| Data source | Static YAML files | Live Infrahub API or JSON export |
| Data model | Loose dicts | Typed Python dataclasses |
| Inventory | Nornir SimpleInventory | Custom InfrahubInventory plugin |
| Validation | None | Dataclass type checking |
| Template context | `host.data["key"]` | `device.property` (computed) |

## Quick Start

```bash
# Install
pip install -e ".[dev]"

# From Infrahub (live):
python nr_generate.py --url https://infrahub.example.com --token TOKEN --network-type edge

# From saved JSON (offline / testing):
python nr_generate.py --from-json tests/fixtures/sample_devices.json --network-type edge

# Filter to specific hosts:
python nr_generate.py --from-json tests/fixtures/sample_devices.json --filter edge01.sfo1

# Specify output directory:
python nr_generate.py --from-json tests/fixtures/sample_devices.json --output-dir ./configs
```

## Project Structure

```
nornir-infrahub-automation/
├── nr_generate.py              # CLI entry point
├── lib/
│   ├── config.py               # Constants (ASNs, POP codes, field maps)
│   ├── models.py               # Device/Interface/BGP dataclasses
│   ├── infrahub_client.py      # Dual-mode data loading (SDK or JSON)
│   ├── inventory.py            # Custom Nornir inventory plugin
│   ├── render.py               # Jinja2 rendering engine
│   ├── roles.py                # Convention-based feature discovery
│   └── filters.py              # Custom Jinja2 filters
├── config_templates/
│   └── roles/
│       ├── backbone/           # MPLS WAN (domain: _common + pe)
│       ├── edge/               # Internet peering (flat)
│       ├── fabric/             # EVPN/VXLAN datacenter (flat)
│       └── flexvpn/            # Site VPN (domain: _common + vpnce)
├── queries/                    # GraphQL query files
├── transforms/                 # Infrahub Python transforms
└── tests/
    └── fixtures/               # Sample JSON for offline testing
```

## Template Discovery

Templates use a **convention-based** numbered directory system:

```
config_templates/roles/<role>/<NNN_FEATURE>/templates/<platform>/
  ├── <feature>.j2          # Entry point
  └── include/              # Sub-templates
```

The numeric prefix (100, 200, 300...) controls render order. Features are auto-discovered by scanning the filesystem.

### Domain Inheritance

Roles can share common features via a `_common/` directory:

```
backbone/
  _common/       ← shared: BASECONF, DATAPLANE, IGP, BFD, SR-MPLS, MACSEC
  pe/            ← adds: BGP, SERVICES (inherits all _common features)
```

## Data Model (Key Dataclasses)

**Device** — top-level, with computed properties:
- `device.loopback0` → Loopback0 LogicalInterface
- `device.internal_interfaces` → cross-connect bundles
- `device.peering_interfaces` → external peering (ipt/pni/ppni/ixp)
- `device.server_interfaces` → host-facing L3 ports
- `device.ibgp_sessions` / `device.ebgp_sessions` → BGP by type

**LogicalInterface** — bundles/loopbacks with provider, members, IP addressing
**PhysicalInterface** — physical ports with optic/breakout info
**BGPNeighbor** — sessions with provider, ASN, route policies

## Custom Jinja2 Filters

| Filter | Example | Result |
|--------|---------|--------|
| `ip` | `"10.0.0.1/31" \| ip` | `10.0.0.1` |
| `netmask` | `"10.0.0.0/24" \| netmask` | `255.255.255.0` |
| `peer_ip` | `"10.0.0.0/31" \| peer_ip` | `10.0.0.1` |
| `peer_ip_with_mask` | `"10.0.0.0/31" \| peer_ip_with_mask` | `10.0.0.1/31` |
| `peer_ipv6_with_mask` | `"2001:db8::/127" \| peer_ipv6_with_mask` | `2001:db8::1/127` |
| `asn_dot` | `4252545016 \| asn_dot` | `64899.12008` |
| `regex_search` | `"HundredGigE0/0/0/1" \| regex_search("(\d+/\d+/\d+/\d+)")` | `["0/0/0/1"]` |

## Infrahub Integration

The project supports two data paths:

1. **Live SDK** — queries Infrahub GraphQL API with batched relationship fetching
2. **Offline JSON** — loads from a saved GraphQL export file

Both paths produce identical `Device` dataclasses via a shared normalization layer that uses accessor functions (one set for dicts, one for SDK objects).

## License

MIT
