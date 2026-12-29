"""The coding owner CodingToolSocket tests stand in for the real CodingToolOwner."""

import secrets
from dataclasses import dataclass, field
from pathlib import Path

from agent_comms.projects.storage_projection import StorageProjectionReadings
from agent_comms.registry.thread_identity import OfferedTools, UnobservedTools


class OwnerDouble:
    """A coding owner whose thread was offered nothing beyond the declared tools; each
    test overrides only how it answers ``allow``."""

    offered = UnobservedTools()

    def __init__(self) -> None:
        self.input_id = secrets.token_hex(16)
        self.storage_readings = StorageProjectionReadings()


@dataclass(frozen=True)
class LaunchDouble:
    root: Path


@dataclass(frozen=True)
class TurnDouble:
    launch: LaunchDouble
    offered: OfferedTools = field(default_factory=UnobservedTools)

    @classmethod
    def at(cls, root: Path) -> "TurnDouble":
        return cls(LaunchDouble(root))
