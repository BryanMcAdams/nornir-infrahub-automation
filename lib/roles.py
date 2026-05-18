"""Convention-based feature discovery from the template filesystem.

Features are discovered by scanning numbered directories under:
    config_templates/roles/<role>/<NNN_FEATURE>/templates/<platform>/

Directory naming convention:
    100_BASECONF/  200_DATAPLANE/  300_IGP/  ...

The numeric prefix controls render order. The feature name is everything
after the first underscore. If no prefix exists, the directory name is
used as-is and sorts alphabetically after all prefixed entries.

Domain-based inheritance:
    Roles can live inside a domain directory alongside a ``_common/``
    directory of shared features:

        backbone/
          _common/     ← shared features for all backbone roles
          p/           ← P router (inherits _common)
          pe/          ← PE router (inherits _common, adds BGP/SERVICES)

    Discovery merges _common + role-specific. Role-specific features
    override _common when they share the same feature name.

    Flat roles (edge/, fabric/, flexvpn/) have no _common and work as-is.

Role resolution:
    Given role name "pe", the resolver checks:
      1. roles/pe/             (flat role — exact match)
      2. roles/<domain>/pe/    (domain role — scan domain dirs)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from lib.config import UNPREFIXED_FEATURE_SORT_KEY

TEMPLATE_BASE = Path(__file__).resolve().parent.parent / "config_templates" / "roles"

_PREFIX_RE = re.compile(r"^(\d+)_(.+)$")


@dataclass
class Feature:
    """A discovered configuration feature."""
    name: str       # e.g. "BASECONF", "BGP"
    template: str   # entry-point template filename, e.g. "baseconf.j2"
    sort_key: int   # numeric prefix for ordering (9999 if none)
    source_dir: Path  # absolute path to the feature directory (NNN_FEATURE/)


def _scan_dir(directory: Path, platform: str) -> dict[str, Feature]:
    """Scan a single directory for feature subdirectories. Returns {name: Feature}."""
    features: dict[str, Feature] = {}
    if not directory.is_dir():
        return features

    for feature_dir in directory.iterdir():
        if not feature_dir.is_dir() or feature_dir.name.startswith("_"):
            continue

        m = _PREFIX_RE.match(feature_dir.name)
        if m:
            sort_key = int(m.group(1))
            name = m.group(2)
        else:
            sort_key = UNPREFIXED_FEATURE_SORT_KEY
            name = feature_dir.name

        tpl_dir = feature_dir / "templates" / platform
        if not tpl_dir.is_dir():
            continue

        entry = next(
            (f for f in sorted(tpl_dir.iterdir())
             if f.is_file() and f.suffix == ".j2"),
            None,
        )
        if entry is None:
            continue

        features[name] = Feature(
            name=name, template=entry.name,
            sort_key=sort_key, source_dir=feature_dir,
        )

    return features


def resolve_role(role_name: str) -> tuple[Path, Path | None]:
    """Resolve a role name to (role_dir, common_dir | None).

    Checks flat roles first, then scans domain directories.
    """
    # 1. Flat role — direct child of TEMPLATE_BASE
    flat = TEMPLATE_BASE / role_name
    if flat.is_dir():
        return flat, None

    # 2. Domain role — look for <domain>/<role_name>/ alongside <domain>/_common/
    for domain_dir in TEMPLATE_BASE.iterdir():
        if not domain_dir.is_dir() or domain_dir.name.startswith("_"):
            continue
        candidate = domain_dir / role_name
        if candidate.is_dir():
            common = domain_dir / "_common"
            return candidate, common if common.is_dir() else None

    return flat, None  # fallback — will fail gracefully in discover_features


@lru_cache(maxsize=None)
def discover_features(role_name: str, platform: str) -> list[Feature]:
    """Discover features for a role/platform pair.

    Results are cached by (role_name, platform) since the template
    filesystem doesn't change during a process lifetime.

    For domain roles (e.g. wan/pe), merges _common features with
    role-specific features. Role-specific overrides _common on name collision.
    """
    role_dir, common_dir = resolve_role(role_name)

    merged: dict[str, Feature] = {}

    # Load common features first (if domain role)
    if common_dir:
        merged = _scan_dir(common_dir, platform)

    # Overlay role-specific features
    merged.update(_scan_dir(role_dir, platform))

    result = list(merged.values())
    result.sort(key=lambda f: f.sort_key)
    return result


def template_dir(feature: Feature, platform: str) -> Path:
    """Resolve the template directory for a discovered feature."""
    return feature.source_dir / "templates" / platform
