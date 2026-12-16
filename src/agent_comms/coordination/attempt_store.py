"""Attempt store: owned coordinator state and transitions."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.coordination.owner_fence import OwnerFence
from agent_comms.coordination.snapshot import RecoverySnapshot


@dataclass(frozen=True, slots=True)
class StartResult:
    snapshot: RecoverySnapshot
    fence: OwnerFence




