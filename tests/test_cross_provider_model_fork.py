"""Tests for generic provider-driven model catalog and cross-provider switch -> fork."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agent_comms.cli_bridges.claude_session_state import (
    AssistantMessage,
    ClaudeSession,
    ClaudeUsage,
)
from agent_comms.cli_verbs.cli_command import TargetEdit
from agent_comms.cli_verbs.configure import ConfigureCliCommand
from agent_comms.execution.acp import CommsAgent
from agent_comms.execution.config_options import DiscoveredModels, ModelConfigOption
from agent_comms.execution.pi_native_backend import PiNativeBackend
from agent_comms.execution.runtime_observations import CliSessionObservation
from agent_comms.errors import RelationViolationError
from agent_comms.execution.antigravity_backend import AntigravityAcpBackend
from agent_comms.execution.pi_vocabulary import (
    HighThinkingLevel,
    LowThinkingLevel,
    NoThinkingOverride,
)
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.installer.harness_install import ClaudeCodeHarness
from agent_comms.messaging.channel_targets import CommandTarget
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_model import (
    CliInboxSelection,
    CliInboxThreadModel,
    DeclaredModel,
    HarnessThreadModel,
    ThreadModel,
    UndeclaredModel,
)
from agent_comms.registry.thread_status import NoBridgeThreadStatus, StoppedThreadStatus
from agent_comms.registry.thread_text import ForkedParent
from agent_comms.registry.threads import (
    ChosenModel,
    CliInboxModelChoice,
    ExternalThread,
    HarnessModelChoice,
    ModelChoice,
    NativeThread,
)
from agent_comms.transport.tool_invocation import invoke_tool
from agent_comms.transport.tool_caller import HumanCaller, ThreadCaller
from conftest import installed_comms


def test_cross_provider_detection_and_generic_provider_catalog() -> None:
    anthropic_sonnet = DeclaredModel("anthropic/claude-sonnet-4-5")
    anthropic_opus = ChosenModel("anthropic/claude-opus-4-6")
    codex_gpt = ChosenModel("openai-codex/gpt-5.6-sol")
    agy_gemini = ChosenModel("antigravity/gemini-4-neon")

    assert not anthropic_opus.crosses_provider_from(anthropic_sonnet)
    assert not anthropic_opus.crosses_provider_from(UndeclaredModel())
    assert anthropic_opus.crosses_provider_from(CliInboxThreadModel())
    assert codex_gpt.crosses_provider_from(anthropic_sonnet)
    assert agy_gemini.crosses_provider_from(anthropic_sonnet)
    assert agy_gemini.crosses_provider_from(codex_gpt)



def test_cross_provider_model_switch_forks_preserving_parent(tmp_path: Path) -> None:
    comms = installed_comms(tmp_path / "wire")
    session_path = comms.root / "native-sessions" / "designer.jsonl"
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.parent.chmod(0o700)
    session_path.write_text('{"type":"session","version":3,"id":"designer-orig","timestamp":"2026-01-01T00:00:00Z","cwd":"/tmp"}\n')
    session_path.chmod(0o600)
    original = comms.registry.declare(
        NativeThread(
            "designer",
            frozenset({"comms", "ux"}),
            Checkout(tmp_path),
            model=DeclaredModel("anthropic/claude-sonnet-4-5"),
            thinking_level=HighThinkingLevel,
            session_file=RegistrySessionLocation.from_path(session_path, comms.root),
        ),
        StoppedThreadStatus(),
    )

    captured_owner = FieldCodec.encode(comms.threads.connection(original.name).owner)
    # 1. Same-provider switch updates in place with no forked_from field.
    same_reply = invoke_tool(
        comms,
        "comms_model",
        {"owner": captured_owner, "thread": "designer", "model": "anthropic/claude-opus-4-6"},
        caller=HumanCaller(),
    )
    assert same_reply["thread"] == "designer"
    assert same_reply["model"] == "anthropic/claude-opus-4-6"
    assert "forked_from" not in same_reply
    after_same = comms.registry.require("designer")
    assert after_same.model == DeclaredModel("anthropic/claude-opus-4-6")
    assert after_same.session_file == original.session_file

    # 2. Cross-provider switch (anthropic -> openai-codex) automatically forks a child thread.
    forked_reply = invoke_tool(
        comms,
        "comms_model",
        {
            "owner": captured_owner,
            "thread": "designer",
            "model": "openai-codex/gpt-5.6-sol",
            "thinking_level": "low",
        },
        caller=HumanCaller(),
    )
    assert forked_reply["thread"] == "designer-openai-codex"
    assert forked_reply["forked_from"] == "designer"
    assert forked_reply["model"] == "openai-codex/gpt-5.6-sol"
    assert forked_reply["thinking_level"] == "low"

    # Parent thread stays completely intact (original provider, model, and session file).
    parent_after = comms.registry.require("designer")
    assert parent_after.model == DeclaredModel("anthropic/claude-opus-4-6")
    assert parent_after.session_file == original.session_file
    assert parent_after.thinking_level is HighThinkingLevel

    # Child thread carries ForkedParent, inherited tags, target model, and fresh session file.
    child = comms.registry.require("designer-openai-codex")
    assert isinstance(child, NativeThread)
    assert child.parent == ForkedParent("designer")
    assert child.tags == frozenset({"comms", "ux"})
    assert child.model == DeclaredModel("openai-codex/gpt-5.6-sol")
    assert child.thinking_level is LowThinkingLevel
    assert child.backend is PiNativeBackend
    assert child.session_file != original.session_file

    # 3. Switching to another provider with a distinct backend forks onto AntigravityAcpBackend.
    agy_reply = invoke_tool(
        comms,
        "comms_model",
        {"owner": captured_owner, "thread": "designer", "model": "antigravity/gemini-4-neon"},
        caller=HumanCaller(),
    )
    assert agy_reply["thread"] == "designer-antigravity"
    assert agy_reply["forked_from"] == "designer"
    agy_child = comms.registry.require("designer-antigravity")
    assert agy_child.backend is AntigravityAcpBackend
    assert agy_child.parent == ForkedParent("designer")

    # 4. Repeating the same cross-provider switch allocates a collision-free -2 fork name.
    second_agy = invoke_tool(
        comms,
        "comms_model",
        {"owner": captured_owner, "thread": "designer", "model": "antigravity/claude-opus-5-5"},
        caller=HumanCaller(),
    )
    assert second_agy["thread"] == "designer-antigravity-2"
    assert second_agy["forked_from"] == "designer"


def test_a_cli_inbox_spelling_decodes_as_its_own_model_choice() -> None:
    """A native choice refuses the CLI-inbox spelling, so the union reaches the member that
    owns it instead of aborting inside the native model's provider decode."""
    assert FieldCodec.decode(ModelChoice, CliInboxSelection.wire_value) == CliInboxModelChoice()
    assert FieldCodec.decode(ModelChoice, "anthropic/claude-opus-4-6") == ChosenModel(
        "anthropic/claude-opus-4-6")



class RecordedSessions:
    """Claude Code's tmux sessions as the harness sees them, recorded instead of launched."""

    def __init__(self, monkeypatch) -> None:
        self.running: dict[str, tuple[str, Path]] = {}
        self.starts = 0
        from agent_comms.installer.model_listing import CatalogModel, ListedModels
        monkeypatch.setattr(ClaudeCodeHarness, "installed", classmethod(lambda cls: True))
        monkeypatch.setattr(ClaudeCodeHarness, "admitted_by", classmethod(lambda cls, access: True))
        async def _listed(cls, models, worktree):
            return ListedModels((CatalogModel("Opus", "claude_code:opus", ""),))
        monkeypatch.setattr(ClaudeCodeHarness, "listed", classmethod(_listed))
        monkeypatch.setattr(ClaudeCodeHarness, "listing_key", classmethod(lambda cls, models, worktree: ("claude-stub", worktree)))
        monkeypatch.setattr(ClaudeCodeHarness, "require_startable", classmethod(lambda cls: None))
        monkeypatch.setattr(ClaudeCodeHarness, "running",
                            classmethod(lambda cls, thread: thread in self.running))
        monkeypatch.setattr(ClaudeCodeHarness, "stop",
                            classmethod(lambda cls, thread: self.running.pop(thread, None)))

        def start(cls, thread: str, model: str, worktree: Path) -> None:
            if thread not in self.running:
                self.starts += 1
                self.running[thread] = (model, worktree)
        monkeypatch.setattr(ClaudeCodeHarness, "start", classmethod(start))


def test_an_agent_cannot_pick_a_harness_model(tmp_path: Path, monkeypatch) -> None:
    """A session spends the owner's usage, so only the owner's pick starts one: a thread caller
    holding comms_model is refused before anything changes."""
    sessions = RecordedSessions(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    native = comms.registry.declare(
        NativeThread("designer", frozenset({"comms"}), Checkout(tmp_path),
                     model=DeclaredModel("anthropic/claude-sonnet-4-5")),
        StoppedThreadStatus(),
    )
    with pytest.raises(Exception, match="Only a human UI caller"):
        invoke_tool(comms, "comms_model", {
            "owner": FieldCodec.encode(comms.threads.connection(native.name).owner),
            "thread": "designer", "model": "claude_code:opus"},
            caller=ThreadCaller("designer"))
    assert comms.registry.require("designer") == native
    assert sessions.starts == 0



def test_a_threads_claude_session_is_found_and_stopped_by_its_exact_name(
    tmp_path: Path, monkeypatch,
) -> None:
    """tmux targets match by prefix: with only `comms-ab` running, thread `a` must not see it as
    its own session, and stopping `a` must leave `ab` running."""
    server = f"comms-test-{tmp_path.name}"
    monkeypatch.setattr(ClaudeCodeHarness, "tmux", ("tmux", "-L", server))
    try:
        subprocess.run(("tmux", "-L", server, "new-session", "-d", "-s", "comms-ab", "sleep", "60"),
                       check=True)
        assert ClaudeCodeHarness.running("ab")
        assert not ClaudeCodeHarness.running("a")
        ClaudeCodeHarness.stop("a")
        assert ClaudeCodeHarness.running("ab")
        ClaudeCodeHarness.stop("ab")
        assert not ClaudeCodeHarness.running("ab")
    finally:
        subprocess.run(("tmux", "-L", server, "kill-server"), capture_output=True)


def configure_edit(tmp_path: Path, *threads: str, model: str = "claude_code:opus") -> TargetEdit:
    return TargetEdit(ConfigureCliCommand,
                      ConfigureCliCommand.selected_targets(tuple(CommandTarget.named(t) for t in threads)),
                      {"model": json.dumps(model)}, project=Checkout(tmp_path))


def without_pi_discovery(monkeypatch) -> None:
    """Native Pi lists no models here; the harness and CLI-inbox picks come from Core's catalog."""
    async def nothing_discovered(self, owner, worktree):
        return []
    monkeypatch.setattr(DiscoveredModels, "choices", nothing_discovered)


def declare_native(comms, tmp_path: Path, *names: str, thinking_level=NoThinkingOverride) -> None:
    for name in names:
        comms.registry.declare(
            NativeThread(name, frozenset({"comms"}), Checkout(tmp_path),
                         model=DeclaredModel("anthropic/claude-sonnet-4-5"),
                         thinking_level=thinking_level),
            StoppedThreadStatus(),
        )


@pytest.mark.parametrize(("model", "thread"), [("cli-inbox", "designer"),
                                               ("claude_code:opus", "designer-claude_code")])
def test_a_thread_with_a_thinking_level_moves_to_a_cli_inbox_model(
    tmp_path: Path, monkeypatch, model: str, thread: str,
) -> None:
    """A CLI inbox model takes no thinking level, so the thread's stored level has nothing to
    be checked against: Configure moves the thread (or forks it onto a harness, another
    provider) instead of refusing "high" against an empty list of levels."""
    RecordedSessions(monkeypatch)
    without_pi_discovery(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    declare_native(comms, tmp_path, "designer", thinking_level=HighThinkingLevel)

    invoke_tool(comms, "comms_target_edit",
                {"edit": FieldCodec.encode(configure_edit(tmp_path, "designer", model=model))},
                caller=HumanCaller())
    assert comms.registry.require(thread).catalog_model(UndeclaredModel()).to_wire() == model


def test_the_owners_configure_edit_starts_the_harness_session(tmp_path: Path, monkeypatch) -> None:
    """The owner's Configure dialog runs the configure verb through comms_target_edit, which
    acts as the owner, so picking Claude Code there starts its session. Configure takes one
    thread; a selection of two is refused before either starts."""
    sessions = RecordedSessions(monkeypatch)
    without_pi_discovery(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    declare_native(comms, tmp_path, "designer", "reviewer", "planner")

    invoke_tool(comms, "comms_target_edit",
                {"edit": FieldCodec.encode(configure_edit(tmp_path, "designer"))}, caller=HumanCaller())
    assert comms.registry.require("designer-claude_code").model == HarnessThreadModel("claude_code:opus")
    assert sessions.running == {"designer-claude_code": ("opus", tmp_path)}

    with pytest.raises(Exception, match="single target"):
        invoke_tool(comms, "comms_target_edit",
                    {"edit": FieldCodec.encode(configure_edit(tmp_path, "reviewer", "planner"))},
                    caller=HumanCaller())
    assert sessions.starts == 1


def test_neither_an_agent_nor_a_command_line_configures_a_harness_model(
    tmp_path: Path, monkeypatch,
) -> None:
    """A thread caller is refused before any target runs; the configure and target-edit
    command lines never stand for the owner."""
    sessions = RecordedSessions(monkeypatch)
    without_pi_discovery(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    declare_native(comms, tmp_path, "designer")
    native = comms.registry.require("designer")

    with pytest.raises(Exception, match="Only a human UI caller"):
        invoke_tool(comms, "comms_target_edit",
                    {"edit": FieldCodec.encode(configure_edit(tmp_path, "designer"))},
                    caller=ThreadCaller("designer"))
    with pytest.raises(RelationViolationError, match="owner's pick in the app"):
        configure_edit(tmp_path, "designer").apply(comms)
    with pytest.raises(RelationViolationError, match="owner's pick in the app"):
        ConfigureCliCommand(name="designer", model=HarnessModelChoice("claude_code:opus")).apply(comms)
    assert comms.registry.require("designer") == native
    assert sessions.starts == 0


def declare_designer(comms, tmp_path: Path, name: str) -> NativeThread:
    return comms.registry.declare(
        NativeThread(name, frozenset({"comms"}), Checkout(tmp_path),
                     model=DeclaredModel("anthropic/claude-sonnet-4-5")),
        StoppedThreadStatus(),
    )


@pytest.mark.asyncio
async def test_an_acp_pick_and_a_comms_model_pick_of_one_cross_provider_model_agree(
    tmp_path: Path, monkeypatch,
) -> None:
    """Core makes one decision for "pick model M for thread T": the owner's pick in its ACP
    session takes the same path comms_model takes, so both fork the same child and leave the
    parent as it was."""
    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "anthropic/claude-sonnet-4-5,openai-codex/gpt-5.6-sol")
    comms = installed_comms(tmp_path / "wire")
    owner = CommsAgent(comms, auto_wake=False)
    try:
        acp_parent = declare_designer(comms, tmp_path, "designer")
        tool_parent = declare_designer(comms, tmp_path, "reviewer")
        option = owner.inputs.configuration.catalog_for(ModelConfigOption)
        await option.apply(owner.sessions.config, acp_parent, "openai-codex/gpt-5.6-sol")
        reply = invoke_tool(comms, "comms_model",
                            {"owner": FieldCodec.encode(comms.threads.connection(tool_parent.name).owner),
                             "thread": "reviewer", "model": "openai-codex/gpt-5.6-sol"},
                            caller=HumanCaller())
    finally:
        await owner.shutdown()

    assert reply["forked_from"] == "reviewer"
    outcomes = []
    for parent, child_name in ((acp_parent, "designer-openai-codex"),
                               (tool_parent, reply["thread"])):
        child = comms.registry.require(child_name)
        kept = comms.registry.require(parent.name)
        outcomes.append((type(child), child.parent == ForkedParent(parent.name), child.model,
                         child.backend, kept.model, kept.session_file == parent.session_file))
    assert outcomes[0] == outcomes[1] == (
        NativeThread, True, DeclaredModel("openai-codex/gpt-5.6-sol"), PiNativeBackend,
        DeclaredModel("anthropic/claude-sonnet-4-5"), True)


def test_a_cli_inbox_thread_reports_the_model_its_cli_runs(tmp_path: Path) -> None:
    """The model a CLI inbox thread runs is the one its bridge saw answer, with the harness
    that ran it, and that is what a picker marks current: the CLI is the thread's provider,
    not an opaque plain CLI inbox row."""
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(
        ExternalThread("cli", frozenset({"comms"}), Checkout(tmp_path)), NoBridgeThreadStatus())
    answered = ClaudeSession().answered(AssistantMessage(
        content=[], model="claude-opus-4-6", usage=ClaudeUsage(input_tokens=1200)))
    comms.agents.observe_runtime_info("cli", answered.observation)
    comms.agents.observe_runtime_info("cli", CliSessionObservation(
        session="8f1c", directory=str(tmp_path / "elsewhere")))

    record = comms.configuration.answer("cli")

    assert record.model == "claude_code:claude-opus-4-6"
    assert record.connection.running_model == HarnessThreadModel("claude_code:claude-opus-4-6")
    assert record.status_label.startswith("claude-opus-4-6 (Claude Code)")
    lines = record.connection_lines()
    assert "Model: claude-opus-4-6 (Claude Code)" in lines
    assert "CLI session: 8f1c" in lines
    assert f"CLI directory: {tmp_path / 'elsewhere'} (thread worktree is {tmp_path})" in lines


@pytest.mark.parametrize("setting", [{"thinking_level": "high"}, {"service_tier": "priority"}])
def test_a_cli_inbox_thread_refuses_a_setting_its_cli_picks_itself(
    tmp_path: Path, setting: dict,
) -> None:
    """A CLI inbox thread's CLI picks its own thinking level and provider tier: a request for
    either is refused with that reason, and the thread is left as it was."""
    comms = installed_comms(tmp_path / "wire")
    declared = comms.registry.declare(
        ExternalThread("cli", frozenset({"comms"}), Checkout(tmp_path)), NoBridgeThreadStatus())
    with pytest.raises(RelationViolationError, match="runs on a CLI inbox, whose CLI picks its own"):
        invoke_tool(comms, "comms_model", {
            "owner": FieldCodec.encode(comms.threads.connection(declared.name).owner),
            "thread": "cli", **setting}, caller=HumanCaller())
    assert comms.registry.require("cli") == declared
