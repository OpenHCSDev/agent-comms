"""User-editable workspace, execution, and team-board settings exposed through ``GlobalAgentSettings``.

Follows OpenHCS's scoped dataclass configuration lattice so any user (not just the original
author) can tailor owner identity, checkout/scratch roots, turn/background timeouts, and
team-board enforcement policies from Settings with per-field and per-section reset.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.configuration_record import ConfigurationRecord
from python_introspect.nominal.field_codec import Description
from python_introspect import FieldLabel


@dataclass(frozen=True, kw_only=True)
class WorkspaceSettings(ConfigurationRecord):
    """Owner identity and storage root preferences for this workspace."""

    owner_name: Annotated[
        str,
        Description("Display name of the workspace owner used in rule-gate prompts and probes"),
    ] = "Owner"
    checkout_root: Annotated[
        str,
        Description("Root directory for managed worktrees (default ~/wt)"),
    ] = "~/wt"
    scratch_root: Annotated[
        str,
        Description("Root directory for disposable scratch output (default ~/.cache/agent-scratch)"),
    ] = "~/.cache/agent-scratch"

    def resolved_owner_name(self) -> str:
        cleaned = self.owner_name.strip()
        return cleaned if cleaned else "Owner"

    def resolved_checkout_base(self, default: Path) -> Path:
        cleaned = self.checkout_root.strip()
        return Path(cleaned).expanduser() if cleaned else default

    def resolved_scratch_base(self, default: Path) -> Path:
        cleaned = self.scratch_root.strip()
        return Path(cleaned).expanduser() if cleaned else default


@dataclass(frozen=True, kw_only=True)
class ExecutionSettings(ConfigurationRecord):
    """Turn watchdog, background-run, and harness RPC timeout settings."""

    model_progress_timeout_seconds: Annotated[
        float,
        FieldLabel("Model progress timeout (s)"),
        Description(
            "Seconds without model RPC progress before aborting a Pi turn "
            "(0 disables the watchdog so long thinking or slow providers are never cut off)"
        ),
    ] = 0.0
    prompt_start_timeout_seconds: Annotated[
        float,
        FieldLabel("Prompt start timeout (s)"),
        Description("Seconds to wait for Pi RPC to acknowledge a submitted prompt"),
    ] = 180.0
    background_run_timeout_seconds: Annotated[
        int,
        FieldLabel("Background run timeout (s)"),
        Description("Default timeout in seconds for detached run_background shell commands"),
    ] = 3600
    background_run_retention_hours: Annotated[
        int,
        FieldLabel("Background run retention (h)"),
        Description("Hours to retain completed background run records after telling their thread"),
    ] = 24
    antigravity_rpc_timeout_seconds: Annotated[
        float,
        FieldLabel("Antigravity RPC timeout (s)"),
        Description("Seconds to wait for one Antigravity ACP JSON-RPC control call"),
    ] = 60.0
    antigravity_reply_quiet_seconds: Annotated[
        float,
        FieldLabel("Antigravity reply quiet (s)"),
        Description("Quiet-silence seconds before an Antigravity ACP reply frame transitions"),
    ] = 15.0

    def resolved_model_progress_timeout(self) -> float:
        value = float(self.model_progress_timeout_seconds)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(
                f"model_progress_timeout_seconds must be finite and >= 0, got {value!r}"
            )
        return value

    def resolved_prompt_start_timeout(self) -> float:
        value = float(self.prompt_start_timeout_seconds)
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(
                f"prompt_start_timeout_seconds must be positive and finite, got {value!r}"
            )
        return value

    def resolved_background_run_timeout(self) -> int:
        value = int(self.background_run_timeout_seconds)
        if value <= 0:
            raise ValueError(
                f"background_run_timeout_seconds must be positive, got {value!r}"
            )
        return value

    def resolved_background_run_retention_seconds(self) -> float:
        hours = int(self.background_run_retention_hours)
        if hours <= 0:
            raise ValueError(
                f"background_run_retention_hours must be positive, got {hours!r}"
            )
        return float(hours * 3600)

    def resolved_antigravity_rpc_timeout(self) -> float:
        value = float(self.antigravity_rpc_timeout_seconds)
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(
                f"antigravity_rpc_timeout_seconds must be positive and finite, got {value!r}"
            )
        return value

    def resolved_antigravity_reply_quiet(self) -> float:
        value = float(self.antigravity_reply_quiet_seconds)
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(
                f"antigravity_reply_quiet_seconds must be positive and finite, got {value!r}"
            )
        return value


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
    warn_spinning_units: Annotated[
        bool,
        Description(
            "Raise standing-rule alarms when a held order accumulates tool calls with zero source changes"
        ),
    ] = True
    spinning_tool_call_limit: Annotated[
        int,
        FieldLabel("Spinning tool-call limit"),
        Description("Tool calls without source changes before flagging a held order as spinning"),
    ] = 40
    stale_uncommitted_hours: Annotated[
        float,
        FieldLabel("Stale uncommitted hours"),
        Description("Hours uncommitted edits may sit untouched before flagging (0 disables)"),
    ] = 2.0
    idle_window_minutes: Annotated[
        int,
        FieldLabel("Idle executor window (min)"),
        Description("Recent-activity window in minutes used to classify idle executors"),
    ] = 10

    def resolved_spinning_limit(self) -> int:
        value = int(self.spinning_tool_call_limit)
        if value <= 0:
            raise ValueError(f"spinning_tool_call_limit must be positive, got {value!r}")
        return value

    def resolved_stale_uncommitted_seconds(self) -> float:
        value = float(self.stale_uncommitted_hours)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(f"stale_uncommitted_hours must be finite and >= 0, got {value!r}")
        return value * 3600.0

    def resolved_idle_window_seconds(self) -> int:
        value = int(self.idle_window_minutes)
        if value <= 0:
            raise ValueError(f"idle_window_minutes must be positive, got {value!r}")
        return value * 60
