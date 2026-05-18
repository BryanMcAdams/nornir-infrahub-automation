"""Device configuration rendering from Jinja2 templates.

Provides both:
  - render_device_config()     — Nornir task for the CLI pipeline
  - render_device_standalone() — plain function for Infrahub transforms

Jinja2 Environments are cached per (role, platform) so they're built once
and reused across all hosts sharing the same role/platform combination.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from lib.config import CONFIG_SECTION_WIDTH
from lib.filters import FILTERS
from lib.roles import Feature, discover_features, template_dir

if TYPE_CHECKING:
    from lib.models import Device
    from nornir.core.task import Result, Task

logger = logging.getLogger(__name__)

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"


_ACRONYMS = {"IGP", "BFD", "ACL", "BGP", "SNMP", "NTP", "OSPF", "ISIS", "MPLS", "QOS", "VRF", "VXLAN"}


def _format_section_label(name: str) -> str:
    words = name.replace("_", " ").split()
    return " ".join(w.upper() if w.upper() in _ACRONYMS else w.title() for w in words)


_env_cache: dict[tuple[str, ...], Environment] = {}


def _build_environment(features: list[Feature], platform: str) -> Environment | None:
    """Build a Jinja2 Environment whose search path covers all discovered features.

    Cached by the tuple of search paths — identical feature lists for the
    same platform produce the same paths and reuse the compiled environment.
    """
    search_paths: list[str] = []
    for feature in features:
        tpl_dir = template_dir(feature, platform)
        search_paths.append(str(tpl_dir))
        include_dir = tpl_dir / "include"
        if include_dir.is_dir():
            search_paths.append(str(include_dir))

    if not search_paths:
        return None

    cache_key = tuple(search_paths)
    if cache_key in _env_cache:
        return _env_cache[cache_key]

    env = Environment(
        loader=FileSystemLoader(search_paths),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters.update(FILTERS)
    _env_cache[cache_key] = env
    return env


def _render_config(device: Device, host_data: dict) -> str:
    """Core render logic shared by both Nornir task and standalone function.

    Args:
        device: Normalized Device dataclass.
        host_data: Dict of group-level data (asn, nailup_v4, etc.) that
                   templates access via ``host.get("key")``.

    Returns:
        Full rendered configuration text.

    Raises:
        ValueError: If role/platform missing or no features found.
    """
    role_name = device.role.name if device.role else ""
    platform = device.platform

    if not role_name:
        raise ValueError(f"No role defined for {device.name}")
    if not platform:
        raise ValueError(f"No platform defined for {device.name}")

    features = discover_features(role_name, platform)
    if not features:
        raise ValueError(f"No features found for {role_name}/{platform}")
    logger.debug("%s: discovered %d features for %s/%s", device.name, len(features), role_name, platform)

    env = _build_environment(features, platform)
    if env is None:
        raise ValueError(f"No templates for {role_name}/{platform}")

    host_proxy = _HostProxy(host_data)

    config_sections = []
    for feature in features:
        logger.debug("%s: rendering %s (%s)", device.name, feature.name, feature.template)
        try:
            template = env.get_template(feature.template)
            rendered = template.render(host=host_proxy, device=device)
        except Exception as exc:
            raise ValueError(
                f"{device.name}: failed rendering feature {feature.name} "
                f"(template: {feature.template}, source: {feature.source_dir}): {exc}"
            ) from exc

        if not rendered.strip():
            logger.debug("%s: skipping %s — rendered empty", device.name, feature.name)
            continue

        label = _format_section_label(feature.name)
        pad_total = CONFIG_SECTION_WIDTH - len(label) - 2
        pad_left = pad_total // 2
        pad_right = pad_total - pad_left
        config_sections.append(
            f"!! {'─' * pad_left} {label} {'─' * pad_right}\n"
            f"{rendered}"
        )

    if not config_sections:
        raise ValueError(f"No features rendered for {device.name}")

    return "\n!\n".join(config_sections) + "\n!\nend\n"


class _HostProxy(dict):
    """Dict subclass that mimics Nornir Host for templates.

    Supports both ``host.get("key")`` and ``host.name`` attribute access
    so templates work identically whether driven by Nornir or standalone.
    """

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)


def render_device_standalone(device: Device, host_data: dict | None = None) -> str:
    """Render config for a Device without Nornir.

    Used by Infrahub Python transforms. ``host_data`` provides the group-level
    variables that templates access via ``host.get("asn")``, ``host.nailup_v4``,
    etc. If not provided, an empty dict is used.

    Args:
        device: Normalized Device dataclass (from infrahub_client).
        host_data: Group-level template variables.

    Returns:
        Rendered configuration text.
    """
    return _render_config(device, host_data or {})


def render_device_config(task: Task, output_dir: Path | None = None) -> Result:
    """Nornir task: render the full configuration for a single device."""
    from nornir.core.task import Result

    host = task.host
    device = host.data["device"]

    # Collect host-level data from Nornir groups + host identity
    host_data = dict(host)
    host_data["name"] = host.name
    host_data["hostname"] = host.hostname

    try:
        full_config = _render_config(device, host_data)
    except ValueError as exc:
        return Result(host=host, failed=True, result=str(exc))

    out = output_dir or OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    config_file = out / f"{host.name}.cfg"
    config_file.write_text(full_config)
    logger.info("Wrote config: %s (%d bytes)", config_file, len(full_config))

    return Result(host=host, result=full_config, changed=True)
