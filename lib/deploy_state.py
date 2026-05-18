"""Deploy agent state tracking.

Typed models for the per-device deploy state file.  The agent writes this
after every deploy attempt so it can detect changed artifacts and avoid
re-pushing unchanged configs.

State file format: JSON dict keyed by device name, each value is a
serialized DeviceDeployState.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class DeviceDeployState:
    """Per-device deploy state."""

    last_checksum: str = ""
    last_deployed: str = ""
    deployed_by: str = ""
    status: str = ""  # success, failed, rolled_back, pending
    error_message: str = ""
    retry_count: int = 0
    branch_name: str = ""
    proposed_change: str = ""

    def mark_success(self, checksum: str, deployed_by: str, branch: str = "", pc: str = "") -> None:
        self.last_checksum = checksum
        self.last_deployed = datetime.now(timezone.utc).isoformat()
        self.deployed_by = deployed_by
        self.status = "success"
        self.error_message = ""
        self.retry_count = 0
        self.branch_name = branch
        self.proposed_change = pc

    def mark_failed(self, error: str) -> None:
        self.last_deployed = datetime.now(timezone.utc).isoformat()
        self.status = "failed"
        self.error_message = error
        self.retry_count += 1

    def mark_rolled_back(self, error: str) -> None:
        self.last_deployed = datetime.now(timezone.utc).isoformat()
        self.status = "rolled_back"
        self.error_message = error
        self.retry_count += 1

    def needs_deploy(self, artifact_checksum: str) -> bool:
        return artifact_checksum != self.last_checksum


@dataclass
class DeployStateStore:
    """Persistent store for all device deploy states."""

    path: Path
    devices: dict[str, DeviceDeployState] = field(default_factory=dict)

    def __enter__(self):
        self.load()
        return self

    def __exit__(self, *exc):
        self.save()

    def load(self) -> None:
        if not self.path.exists():
            logger.info("No state file at %s — starting fresh", self.path)
            return
        raw: dict[str, Any] = json.loads(self.path.read_text())
        for name, data in raw.items():
            self.devices[name] = DeviceDeployState(**{
                k: v for k, v in data.items()
                if k in DeviceDeployState.__slots__
            })
        logger.info("Loaded deploy state for %d devices from %s", len(self.devices), self.path)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(
            {name: asdict(state) for name, state in self.devices.items()},
            indent=2,
        ) + "\n")

    def get(self, device_name: str) -> DeviceDeployState:
        if device_name not in self.devices:
            self.devices[device_name] = DeviceDeployState()
        return self.devices[device_name]

    def changed_devices(self, artifacts: dict[str, str]) -> list[str]:
        """Return device names whose artifact checksum differs from last deploy.

        Args:
            artifacts: {device_name: checksum} from Infrahub.
        """
        return [
            name for name, checksum in artifacts.items()
            if self.get(name).needs_deploy(checksum)
        ]
