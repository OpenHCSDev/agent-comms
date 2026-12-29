"""Shared single-source rule-gate settings lookup and disabled-gate alarm inspection.

Every rule-gate backend (Pi, Antigravity, Claude Code) inherits ``ScopedRuleDeal`` so
``AgentSettings`` (Global -> Project -> Thread, exposed in the Settings UI) is the one
source of truth for ``rule_gate.*`` across all harnesses.
"""

from __future__ import annotations

import json
from abc import abstractmethod
from pathlib import Path

from agent_comms.execution.native_arguments import ModelProvider
from agent_comms.registry.agent_settings import AgentSettings, default_bus_root
from agent_comms.registry.agent_settings_wire import AgentSettingsScope, GlobalSettingsScope
from agent_comms.team.rule_deal import DealRecord, RuleDeal
from agent_comms_hooks import HookFamily
from agent_comms_hooks.antigravity import ANTIGRAVITY_HOOK_NAME


class ScopedRuleDeal(RuleDeal):
    """Applies model defaults and live ``AgentSettings`` overrides to any ``RuleDeal``."""

    @abstractmethod
    def rule_settings_root(self) -> Path | None:
        """Bus root whose ``agent_settings.json`` governs this session, or ``None``."""

    def rule_settings_scope(self) -> AgentSettingsScope:
        return GlobalSettingsScope()

    def rule_settings_provider(self) -> type[ModelProvider] | None:
        return None

    def stored(self) -> DealRecord:
        record = super().stored()
        provider = self.rule_settings_provider()
        if provider is not None:
            record = record.for_model(provider)
        root = self.rule_settings_root()
        if root is None:
            return record
        return record.with_scoped_overrides(
            lambda current: AgentSettings.at(root).apply_rule_gate_overrides(
                current, self.rule_settings_scope()
            )
        )


class CommsScopedRuleDeal(ScopedRuleDeal):
    """A scoped rule deal seated on a ``Comms`` instance whose root owns its settings."""

    def rule_settings_root(self) -> Path | None:
        return self.comms.root


def _read_json_mapping(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, PermissionError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def rule_gate_disabled_reasons(root: Path, home: Path | None = None) -> tuple[str, ...]:
    """Every active reason rules are not being dealt on this host, unless silenced in Settings."""
    resolved_home = Path.home() if home is None else home
    rule_gate = AgentSettings.at(root).resolve(GlobalSettingsScope()).values.rule_gate
    if rule_gate.silence_off_alarm:
        return ()

    reasons: list[str] = list(rule_gate.mode.disabled_reason)

    stopped_families = HookFamily.stopped(resolved_home)
    if stopped_families:
        names = ", ".join(sorted(family.name for family in stopped_families))
        reasons.append(f"stopped hook families ({names}) in {HookFamily.stopped_path(resolved_home)}")

    claude_settings = _read_json_mapping(resolved_home / ".claude/settings.json")
    if claude_settings.get("disableAllHooks") is True:
        reasons.append(f"disableAllHooks is true in {resolved_home / '.claude/settings.json'}")

    ag_hooks = _read_json_mapping(resolved_home / ".gemini/config/hooks.json")
    ag_entry = ag_hooks.get(ANTIGRAVITY_HOOK_NAME)
    if isinstance(ag_entry, dict) and ag_entry.get("enabled") is False:
        reasons.append(
            f"{ANTIGRAVITY_HOOK_NAME}.enabled is false in {resolved_home / '.gemini/config/hooks.json'}"
        )

    return tuple(reasons)


def default_settings_root_if_present(home: Path | None = None) -> Path | None:
    """Return the host bus root when its directory exists (so standalone tests don't create one)."""
    root = default_bus_root(home)
    return root if root.is_dir() else None
