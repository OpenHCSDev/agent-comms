"""Hierarchical lazy agent settings built on ``objectstate`` and ``FieldCodec``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from objectstate import ScopeKey
from python_introspect.choices import declared_annotation_choices
from python_introspect.jsonable import RegisteredClassChoices, registered_class_from_key
from python_introspect.nominal.field_codec import FieldCodec
from tests.conftest import ui_core_read

from agent_comms.cli_verbs.new import NewThreadCliCommand
from agent_comms.execution.pi_vocabulary import (
    HighThinkingLevel,
    LowThinkingLevel,
    NoThinkingOverride,
    ServiceTier,
    ThinkingLevelField,
)
from agent_comms.execution.process_identity import NO_PROCESS
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.installer.cli_model_settings import (
    CliModelSettings,
    ReasoningPreference,
    ServiceTierPreference,
)
from agent_comms.installer.harness_install import InstalledHarness
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.agent_settings import (
    AgentSettings,
    setting_groups,
)
from agent_comms.registry.agent_settings_store import AgentSettingsStore
from agent_comms.registry.agent_settings_wire import (
    AgentOnlySettingsScope,
    AgentSettingsDocument,
    AgentSettingsScope,
    ChannelSettingsScope,
    GlobalSettingsScope,
    ProjectSettingsScope,
    SavedViewSettingsScope,
    ScopedSettingsProjection,
    ThreadSettingsScope,
)
from agent_comms.registry.native_settings import NativeThreadDefaults
from agent_comms.registry.thread_model import (
    CliInboxThreadModel,
    DeclaredModel,
    ThreadModelField,
    UndeclaredModel,
)
from agent_comms.registry.thread_settings import (
    CliInboxSettings,
    CliTransportMode,
    CliWakePolicy,
    ContextEditPolicy,
    ThreadSettings,
)
from agent_comms.registry.thread_status import StoppedThreadStatus
from agent_comms.registry.threads import (
    ExternalThread,
    ForkThread,
    NativeThread,
    ServiceThread,
    SubagentThread,
)
from agent_comms.registry.workspace_settings import (
    ExecutionSettings,
    TeamBoardSettings,
    WorkspaceSettings,
)
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.team.pi_rule_gate import PiThreadGate
from agent_comms.team.rule_deal import (
    CompactionDealMode,
    DealMode,
    FullDealMode,
    OffRuleCheckPolicy,
    RequiredRuleCheckPolicy,
    RuleCheckPolicy,
    RuleGateSettings,
)
from agent_comms.transport.tools.settings_tools import (
    CommsAgentSettingsTool,
    CommsSetAgentSettingsTool,
)


def test_scope_keys_match_objectstate_scope_key_contract() -> None:
    cases = (
        (GlobalSettingsScope(), ScopeKey(""), "Global"),
        (ProjectSettingsScope("agent-comms"), ScopeKey.of("project", "agent-comms"), "Project agent-comms"),
        (
            ChannelSettingsScope("#comms"),
            ScopeKey.of("channel", "#comms"),
            "Channel #comms",
        ),
        (
            SavedViewSettingsScope("#focus"),
            ScopeKey.of("view", "#focus"),
            "View #focus",
        ),
        (
            ThreadSettingsScope("agent-comms", "comms-a"),
            ScopeKey.of("project", "agent-comms", "thread", "comms-a"),
            "Thread comms-a",
        ),
        (AgentOnlySettingsScope("solo"), ScopeKey.of("agent", "solo"), "Agent solo"),
    )
    for scope, expected_key, expected_label in cases:
        assert scope.scope_id == str(expected_key)
        assert scope.label == expected_label
        assert AgentSettingsScope.parse(scope.scope_id) == scope

    # Legacy project-nested channel scope IDs upgrade transparently to orthogonal channels.
    assert AgentSettingsScope.parse("project::agent-comms::channel::#comms") == ChannelSettingsScope("#comms")

    for bad in ("project", "project::", "project::a::unknown::b", "unknown::x", "::a"):
        with pytest.raises(ValueError):
            AgentSettingsScope.parse(bad)


def test_workspace_inheritance_and_mro_diamond_lattice_cascade_and_reset(tmp_path: Path) -> None:
    settings = AgentSettings.at(tmp_path)
    global_scope = GlobalSettingsScope()
    project_scope = ProjectSettingsScope("agent-comms")
    thread_scope = ThreadSettingsScope("agent-comms", "comms-a")

    # Baseline: everything inherits from GlobalAgentSettings defaults.
    initial = settings.resolve(thread_scope)
    assert initial.values.thread.model == NativeThreadDefaults.model
    assert initial.values.thread.thinking_level is HighThinkingLevel
    assert initial.values.thread.service_tier is ServiceTier.STANDARD
    assert initial.values.thread.context_edit_policy is ContextEditPolicy.OPTIONAL
    assert initial.values.rule_gate.mode is CompactionDealMode
    assert initial.values.rule_gate.audit is OffRuleCheckPolicy

    # Author overrides at project and thread scopes.
    settings.update_scope(
        project_scope,
        {"thread.thinking_level": "low", "rule_gate.mode": "full", "rule_gate.audit": "required"},
    )
    settings.update_scope(
        thread_scope,
        {"rule_gate.audit": "off", "rule_gate.owner_prompts": 3},
    )

    resolved = settings.resolve(thread_scope)
    assert resolved.values.thread.thinking_level is LowThinkingLevel
    assert resolved.values.rule_gate.mode is FullDealMode
    assert resolved.values.rule_gate.audit is OffRuleCheckPolicy
    assert resolved.values.rule_gate.owner_prompts == 3

    projection = resolved.to_projection()
    assert projection.scope == "project::agent-comms::thread::comms-a"
    assert projection.ancestry == (
        "",
        "project::agent-comms",
        "project::agent-comms::thread::comms-a",
    )
    assert projection.layers == {
        "": {},
        "project::agent-comms": {
            "thread.thinking_level": "low",
            "rule_gate.mode": "full",
            "rule_gate.audit": "required",
        },
        "project::agent-comms::thread::comms-a": {
            "rule_gate.audit": "off",
            "rule_gate.owner_prompts": 3,
        },
    }
    assert projection.resolved["rule_gate.owner_prompts"].source_scope == thread_scope.scope_id
    assert projection.resolved["rule_gate.owner_prompts"].authored is True
    assert projection.resolved["thread.thinking_level"].source_scope == project_scope.scope_id
    assert projection.resolved["thread.thinking_level"].source_type == "ThreadSettings"
    assert projection.resolved["thread.thinking_level"].authored is False
    assert projection.resolved["rule_gate.mode"].source_scope == project_scope.scope_id
    assert projection.resolved["rule_gate.mode"].source_type == "RuleGateSettings"
    assert projection.resolved["rule_gate.required_reads"].source_scope == ""

    # MRO diamond lattice: base defaults cascade into derived groups via pure Python MRO.
    settings.update_scope(
        global_scope,
        {
            "cli_models.preferred_models": ["shared-model"],
            "reasoning.reasoning": "low",
            "service_tier.service_tier": "priority",
        },
    )
    settings.update_scope(
        project_scope,
        {"codex.preferred_models": ["codex-only"]},
    )
    lattice = settings.resolve(thread_scope)
    assert lattice.values.claude_code.preferred_models == ("shared-model",)
    assert lattice.values.opencode.preferred_models == ("shared-model",)
    assert lattice.values.antigravity.preferred_models == ("shared-model",)
    assert lattice.values.codex.preferred_models == ("codex-only",)
    assert lattice.values.antigravity.reasoning is LowThinkingLevel
    assert lattice.values.codex.reasoning is LowThinkingLevel
    assert lattice.values.thread.service_tier is ServiceTier.PRIORITY
    assert lattice.values.codex.service_tier is ServiceTier.PRIORITY
    assert lattice.resolved_fields["codex.service_tier"].source_type is ServiceTierPreference
    assert lattice.resolved_fields["thread.service_tier"].source_type is ServiceTierPreference

    # Updating global cascades to un-overridden descendants; resetting thread falls back to global.
    settings.update_scope(global_scope, {"rule_gate.owner_prompts": 8})
    settings.update_scope(thread_scope, {"rule_gate.owner_prompts": None})
    after_reset = settings.resolve(thread_scope)
    assert after_reset.values.rule_gate.owner_prompts == 8
    assert after_reset.to_projection().resolved["rule_gate.owner_prompts"].source_scope == ""
    assert after_reset.to_projection().resolved["rule_gate.owner_prompts"].authored is False

    # Clearing the last authored override at a scope prunes that scope entry from disk.
    settings.update_scope(
        project_scope,
        {
            "thread.thinking_level": None,
            "rule_gate.mode": None,
            "rule_gate.audit": None,
            "codex.preferred_models": None,
        },
    )
    assert project_scope.scope_id not in AgentSettingsStore.at(tmp_path).read().scopes


def test_each_group_is_read_exactly_at_the_scopes_it_declares(comms, tmp_path: Path) -> None:
    """A group's override at one scope reaches its live Core reader, and a write there is
    accepted, exactly when the group's ``ReadAt`` names that scope. A stored value at any other
    scope still loads and is never read."""
    project = tmp_path / "proj"
    project.mkdir()
    worker = comms.threads.claim_thread("worker", tags=frozenset(), worktree=Checkout(project))
    thread_scope = ThreadSettingsScope("proj", "worker")
    channel_scope = ChannelSettingsScope("#comms")
    settings = AgentSettings.at(comms.root)

    def new_thread_reads() -> bool:
        return settings.thread_defaults_for(project).thinking_level is LowThinkingLevel

    def session_gate_reads() -> bool:
        return PiThreadGate.of(comms, worker).stored().owner_prompts == 3

    def nothing_reads() -> bool:
        settings.resolve(thread_scope, channel="#comms")
        return False

    def catalogue_reads(group: type, field: str, value: object) -> Callable[[], bool]:
        return lambda: getattr(settings.model_settings_for(project, "worker")[group], field) == value

    readers = {
        CliModelSettings: (
            {"cli_models.preferred_models": ["picked"]},
            catalogue_reads(CliModelSettings, "preferred_models", ("picked",)),
        ),
        ReasoningPreference: (
            {"reasoning.reasoning": "low"},
            catalogue_reads(ReasoningPreference, "reasoning", LowThinkingLevel),
        ),
        ServiceTierPreference: (
            {"service_tier.service_tier": "priority"},
            catalogue_reads(ServiceTierPreference, "service_tier", ServiceTier.PRIORITY),
        ),
        ThreadSettings: ({"thread.thinking_level": "low"}, new_thread_reads),
        RuleGateSettings: ({"rule_gate.owner_prompts": 3}, session_gate_reads),
        WorkspaceSettings: (
            {"workspace.owner_name": "CustomOwner"},
            lambda: settings.workspace_for(ProjectSettingsScope(project.name)).owner_name == "CustomOwner",
        ),
        ExecutionSettings: (
            {"execution.background_run_timeout_seconds": 123},
            lambda: settings.execution_for(thread_scope).background_run_timeout_seconds == 123,
        ),
        TeamBoardSettings: (
            {"team_board.allow_parallel_orders": False},
            lambda: getattr(settings.team_board_for(ProjectSettingsScope(project.name)), 'allow_parallel_orders') == False,
        ),
        CliInboxSettings: ({"cli_inbox.transport": "zmq_tcp"}, nothing_reads),
        **{harness.settings: ({f"{harness.declared_name}.preferred_models": ["picked"]},
                              catalogue_reads(harness.settings, "preferred_models", ("picked",)))
           for harness in InstalledHarness.members_with(InstalledHarness)},
    }
    for group in setting_groups():
        values, reader = readers[group.concrete_type]
        for scope in (*thread_scope.ancestry(), channel_scope, AgentOnlySettingsScope("worker")):
            settings.store.update(lambda _stored: DocumentChange.to(
                AgentSettingsDocument().with_scope_overrides(scope.scope_id, values)))
            declared = group.read_at.reads(scope)
            assert reader() is declared, (group.name, scope.label)
            try:
                settings.update_scope(scope, values, channel="#comms")
            except ValueError as refused:
                assert not declared, refused
            else:
                assert declared, (group.name, scope.label)

    with pytest.raises(ValueError, match=r"\(Global, Project, Thread\); it does not read them at Channel #comms"):
        settings.update_scope(channel_scope, {"rule_gate.owner_prompts": 3}, channel="#comms")


def test_unknown_field_and_invalid_value_fail_loud(tmp_path: Path) -> None:
    settings = AgentSettings.at(tmp_path)
    with pytest.raises(ValueError, match="Unknown agent setting path"):
        settings.update_scope(GlobalSettingsScope(), {"thread.not_a_field": "x"})
    with pytest.raises(Exception):
        settings.update_scope(GlobalSettingsScope(), {"rule_gate.owner_prompts": 0})


def test_thread_rename_and_delete_update_owned_scopes(comms, tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    owner = ProcessIdentity.capture(os.getpid())
    worker = comms.threads.claim_thread(
        "worker", tags=frozenset(), worktree=Checkout(project), process=owner
    )
    settings = AgentSettings.at(comms.root)

    settings.update_scope(GlobalSettingsScope(), {"rule_gate.owner_prompts": 8})
    settings.update_scope(ProjectSettingsScope("proj"), {"thread.thinking_level": "low"})
    settings.update_scope(ThreadSettingsScope("proj", "worker"), {"rule_gate.owner_prompts": 3})
    # Core reads no group at an agent-only scope, but a stored one still follows its thread.
    settings.store.update(lambda stored: DocumentChange.to(stored.with_scope_overrides(
        AgentOnlySettingsScope("worker").scope_id, {"rule_gate.audit": "required"})))

    comms.threads.rename_managed_thread(worker.incarnation, "renamed-worker", owner=owner)
    saved = AgentSettingsStore.at(comms.root).read().scopes
    assert "project::proj::thread::worker" not in saved
    assert "agent::worker" not in saved
    assert saved["project::proj::thread::renamed-worker"] == {"rule_gate.owner_prompts": 3}
    assert saved["agent::renamed-worker"] == {"rule_gate.audit": "required"}
    assert saved[""] == {"rule_gate.owner_prompts": 8}
    assert saved["project::proj"] == {"thread.thinking_level": "low"}

    comms.registry.register(
        replace(comms.registry.require("renamed-worker"), process_identity=NO_PROCESS),
        status=StoppedThreadStatus(),
    )
    comms.threads.delete("renamed-worker")
    after_delete = AgentSettingsStore.at(comms.root).read().scopes
    assert "project::proj::thread::renamed-worker" not in after_delete
    assert "agent::renamed-worker" not in after_delete
    assert after_delete[""] == {"rule_gate.owner_prompts": 8}
    assert after_delete["project::proj"] == {"thread.thinking_level": "low"}


def test_served_mcp_tools_and_wire_codec_round_trip(comms) -> None:
    updated = ui_core_read(
        comms,
        CommsSetAgentSettingsTool(
            scope="project::agent-comms",
            values={"thread.thinking_level": "low", "rule_gate.audit": "required"},
        ),
    )
    assert isinstance(updated, ScopedSettingsProjection)
    assert updated.layers["project::agent-comms"] == {
        "thread.thinking_level": "low",
        "rule_gate.audit": "required",
    }

    read_back = ui_core_read(
        comms,
        CommsAgentSettingsTool(
            scope="project::agent-comms::thread::comms-a",
            channel="#comms",
        ),
    )
    decoded = FieldCodec.decode(ScopedSettingsProjection, FieldCodec.encode(read_back))
    assert decoded == read_back
    assert decoded.resolved["thread.thinking_level"].value == "low"
    assert decoded.resolved["thread.thinking_level"].source_scope == "project::agent-comms"
    assert decoded.resolved["rule_gate.audit"].value == "required"
    assert decoded.resolved["rule_gate.audit"].authored is False


def test_agent_settings_wire_and_store_stay_light_without_objectstate_or_rule_deal() -> None:
    source = Path(__file__).resolve().parents[1] / "src"
    program = f"""
import json, sys
sys.path.insert(0, {str(source)!r})
import agent_comms.registry.agent_settings_wire
import agent_comms.registry.agent_settings_store
import agent_comms.transport.tools.sidebar
print(json.dumps({{
    "objectstate": "objectstate" in sys.modules,
    "rule_deal": "agent_comms.team.rule_deal" in sys.modules,
    "agent_settings": "agent_comms.registry.agent_settings" in sys.modules,
}}))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-c", program],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    loaded = json.loads(completed.stdout)
    assert loaded == {"objectstate": False, "rule_deal": False, "agent_settings": False}


def test_new_thread_bindings_and_undealt_pi_gate_inherit_scoped_settings(comms, tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    settings = AgentSettings.at(comms.root)
    settings.update_scope(GlobalSettingsScope(), {"thread.model": "anthropic/claude-opus-4-6"})
    settings.update_scope(
        ProjectSettingsScope("proj"),
        {
            "thread.thinking_level": "low",
            "thread.service_tier": "priority",
            "rule_gate.mode": "full",
            "rule_gate.audit": "required",
        },
    )

    binding, = NewThreadCliCommand.project_bindings(comms, Checkout(project))
    assert binding.model == DeclaredModel("anthropic/claude-opus-4-6")
    assert binding.thinking_level is LowThinkingLevel
    assert binding.service_tier is ServiceTier.PRIORITY

    worker = comms.threads.claim_thread("worker", tags=frozenset(), worktree=Checkout(project))
    gate = PiThreadGate.of(comms, worker)
    record = gate.stored()
    assert record.mode is FullDealMode
    assert record.audit is RequiredRuleCheckPolicy


def test_declared_family_exposes_registry_key_for_registered_class_choices() -> None:
    mode_choices = dict(RegisteredClassChoices(DealMode).labelled_choices())
    assert mode_choices["compaction"] is CompactionDealMode
    assert mode_choices["full"] is FullDealMode
    assert registered_class_from_key(DealMode, "compaction") is CompactionDealMode

    policy_choices = dict(RegisteredClassChoices(RuleCheckPolicy).labelled_choices())
    assert policy_choices["off"] is OffRuleCheckPolicy
    assert policy_choices["required"] is RequiredRuleCheckPolicy

    thinking_choices = declared_annotation_choices(ThinkingLevelField)
    assert thinking_choices is not None
    labelled = dict(thinking_choices.labelled_choices())
    assert labelled["default (no override)"] is NoThinkingOverride
    assert labelled["high"] is HighThinkingLevel
    assert labelled["low"] is LowThinkingLevel

    model_choices = declared_annotation_choices(ThreadModelField)
    assert model_choices is not None
    model_labelled = dict(model_choices.labelled_choices())
    assert model_labelled["Default (no override)"] == UndeclaredModel()
    assert model_labelled["CLI inbox"] == CliInboxThreadModel()
    assert model_labelled[str(NativeThreadDefaults.model)] == NativeThreadDefaults.model
    assert DeclaredModel("anthropic/claude-opus-4-6") in model_choices.choices()
    assert "not-a-thread-model" not in model_choices.choices()


def test_thread_subclasses_expose_inherited_config_dataclasses_and_objectstate_leaves(
    tmp_path: Path,
) -> None:
    """NativeThread vs ExternalThread (CLI inbox) inherit ThreadConfig and bind cleanly to ObjectState."""
    assert NativeThread.config_type is ThreadSettings
    assert ExternalThread.config_type is CliInboxSettings
    assert NativeThread.tab_kind_label == "Native"
    assert ExternalThread.tab_kind_label == "CLI Inbox"
    assert SubagentThread.tab_kind_label == "Subagent"
    assert ForkThread.tab_kind_label == "Fork"
    assert ServiceThread.tab_kind_label == "Service"

    native = NativeThread(
        "pi-worker",
        frozenset(),
        Checkout(tmp_path),
        model=DeclaredModel("openai/gpt-5.4"),
        thinking_level=LowThinkingLevel,
        service_tier=ServiceTier.PRIORITY,
    )
    cli = ExternalThread(
        "claude-worker",
        frozenset(),
        Checkout(tmp_path),
        model=DeclaredModel("anthropic/claude-opus-4-6"),
    )
    assert isinstance(native.thread_config(), ThreadSettings)
    assert native.thread_config().model == DeclaredModel("openai/gpt-5.4")
    assert native.thread_config().thinking_level is LowThinkingLevel
    assert isinstance(cli.thread_config(), CliInboxSettings)
    assert cli.thread_config().model == DeclaredModel("anthropic/claude-opus-4-6")
    assert cli.thread_config().wake_policy is CliWakePolicy.IMMEDIATE
    assert cli.thread_config().transport is CliTransportMode.ZMQ_IPC


def test_rule_gate_lives_in_settings_and_applies_live_to_a_dealt_thread(team_bus, monkeypatch) -> None:
    """Rule gate is not a separate sidebar ConfigurationCommand tab; editing rule_gate.*
    in Settings applies live to an already-dealt Pi thread gate, whose record is never
    rewritten with a copy of the settings."""
    from agent_comms.cli_verbs.cli_command import ConfigurationCommand, TargetAction
    from agent_comms.cli_verbs.configure_rule_gate import ThreadRuleGateCliCommand
    from agent_comms.team.deal_delivery import EmptyDealDelivery
    from agent_comms.team.pi_rule_gate import PiRedeal
    from agent_comms.team.rule_deal import OffDealMode, OffRuleCheckPolicy, RequiredRuleCheckPolicy
    from agent_comms.transport.served_tools.served import ServedCommsSetAgentSettingsTool

    assert not issubclass(ThreadRuleGateCliCommand, ConfigurationCommand)
    cmd = ThreadRuleGateCliCommand(name="unit-x")
    assert ThreadRuleGateCliCommand.configuration_actions(
        TargetAction((cmd,), ("unit-x",), ThreadRuleGateCliCommand)
    ) == ()

    monkeypatch.setattr(PiRedeal, "delivery", lambda self: EmptyDealDelivery())
    thread = team_bus.registry.require("unit-x")
    gate = PiRedeal.of(team_bus, thread)
    gate.start()
    sources = gate.current().dealt
    thread_scope = ThreadSettingsScope(thread.project_path.name, thread.name)

    # Editing rule_gate.* at Thread scope updates the live dealt gate immediately.
    ServedCommsSetAgentSettingsTool(
        scope=thread_scope.scope_id,
        values={"rule_gate.owner_prompts": 7, "rule_gate.audit": "required"},
    ).answered(team_bus)
    assert gate.current().owner_prompts == 7
    assert gate.current().audit is RequiredRuleCheckPolicy
    assert gate.current().dealt == sources

    # Emergency release writes mode=off at Thread scope; changing a different field at
    # Global scope must NOT clobber it.
    ServedCommsSetAgentSettingsTool(
        scope=thread_scope.scope_id, values={"rule_gate.mode": "off"},
    ).answered(team_bus)
    assert gate.current().mode is OffDealMode
    ServedCommsSetAgentSettingsTool(
        scope=GlobalSettingsScope().scope_id,
        values={"rule_gate.audit": "off"},
    ).answered(team_bus)
    # Thread-level audit override still wins over Global, and mode stays OffDealMode.
    assert gate.current().audit is RequiredRuleCheckPolicy
    assert gate.current().mode is OffDealMode

    # Resetting thread-level overrides (None) falls back to Global/default immediately.
    ServedCommsSetAgentSettingsTool(
        scope=thread_scope.scope_id,
        values={"rule_gate.owner_prompts": None, "rule_gate.audit": None},
    ).answered(team_bus)
    assert gate.current().audit is OffRuleCheckPolicy
    assert gate.current().owner_prompts == RuleGateSettings().owner_prompts
    assert gate.current().mode is OffDealMode
