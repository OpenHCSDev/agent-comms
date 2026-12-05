"""User-editable workspace and team-board settings exposed through ``GlobalAgentSettings``.

Follows OpenHCS's scoped dataclass configuration lattice so any user (not just the original
author) can tailor owner identity, checkout/scratch roots, and team-board enforcement policies
from Global or Project scope in Settings with per-field and per-section reset.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.nominal.configuration_record import ConfigurationRecord
from agent_comms.nominal.field_codec import Description
from python_introspect import FieldLabel


@dataclass(frozen=True, kw_only=True)
class WorkspaceSettings(ConfigurationRecord):
    """Owner identity and storage root preferences for this workspace."""

    owner_name: Annotated[
        str,
        Description("Display name of the workspace owner used in rule-gate prompts and probes"),
    ] = "Tristan"
    checkout_root: Annotated[
        str,
        Description("Root directory for managed worktrees (empty uses ~/wt)"),
    ] = ""
    scratch_root: Annotated[
        str,
        Description("Root directory for disposable scratch output (empty uses ~/.cache/agent-scratch)"),
    ] = ""

    def resolved_owner_name(self) -> str:
        cleaned = self.owner_name.strip()
        return cleaned if cleaned else "owner"

    def resolved_checkout_base(self, default: Path) -> Path:
        cleaned = self.checkout_root.strip()
        return Path(cleaned).expanduser() if cleaned else default

    def resolved_scratch_base(self, default: Path) -> Path:
        cleaned = self.scratch_root.strip()
        return Path(cleaned).expanduser() if cleaned else default


@dataclass(frozen=True, kw_only=True)
class TeamBoardSettings(ConfigurationRecord):
    """Anti-sandbagging and enforcement policy for the comms team board."""

    allow_parallel_orders: Annotated[
        bool,
        Description(
            "Allow assigning or claiming new work even while an older order is open "
            "(prevents TeammateOccupied lockups)"
        ),
    ] = True
    enforce_wording_gates: Annotated[
        bool,
        Description(
            "Refuse orders and board messages on soft/blunt wording regex checks "
            "(off avoids bureaucratic wording loops)"
        ),
    ] = False
    flag_unordered_prs: Annotated[
        bool,
        FieldLabel("Flag unordered PRs"),
        Description(
            "Raise UNORDERED standing-rule alarms for PRs opened without an order "
            "(off lets collaborators ship PRs directly without order ceremony)"
        ),
    ] = False
    require_clean_main_check_diff: Annotated[
        bool,
        Description(
            "Refuse orders whose check command does not already fail on origin/main "
            "(off prevents order-creation deadlocks)"
        ),
    ] = False
