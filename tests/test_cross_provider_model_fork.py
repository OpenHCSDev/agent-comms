"""Tests for generic provider-driven model catalog and cross-provider switch -> fork."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
from zmqruntime import TransportMode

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
from agent_comms.nominal.field_codec import FieldCodec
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
from agent_comms.transport.served_tools.served import invoke_tool
from agent_comms.transport.tool_caller import HumanCaller, ThreadCaller
from agent_comms.transport.tools.model_tools import CommsModelTool, ModelChanged, NamedSubject
from agent_comms.transport.zmq_comms_server import (
    CommsZMQClient,
    CommsZMQConfig,
    CommsZMQServer,
)
from conftest import installed_comms


def test_cross_provider_detection_and_generic_provider_catalog() -> None:
    anthropic_sonnet = DeclaredModel("anthropic/claude-sonnet-4-5")
    anthropic_opus = ChosenModel("anthropic/claude-opus-4-6")
    codex_gpt = ChosenModel("openai-codex/gpt-5.6-sol")
    agy_gemini = ChosenModel("antigravity/gemini-4-neon")

    assert not anthropic_opus.crosses_provider_from(anthropic_sonnet)
    assert not anthropic_opus.crosses_provider_from(UndeclaredModel())
    assert not anthropic_opus.crosses_provider_from(CliInboxThreadModel())
    assert codex_gpt.crosses_provider_from(anthropic_sonnet)
    assert agy_gemini.crosses_provider_from(anthropic_sonnet)
    assert agy_gemini.crosses_provider_from(codex_gpt)



def test_cross_provider_model_switch_forks_preserving_parent(tmp_path: Path) -> None:
    comms = installed_comms(tmp_path / "wire")
    session_path = comms.root / "native-sessions" / "designer.jsonl"
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.write_text('{"type":"session","id":"designer-orig"}\n')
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

    # 1. Same-provider switch updates in place with no forked_from field.
    same_reply = invoke_tool(
        comms,
        "comms_model",
        {"thread": "designer", "model": "anthropic/claude-opus-4-6"},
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
        {"thread": "designer", "model": "antigravity/gemini-4-neon"},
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
        {"thread": "designer", "model": "antigravity/claude-opus-5-5"},
        caller=HumanCaller(),
    )
    assert second_agy["thread"] == "designer-antigravity-2"
    assert second_agy["forked_from"] == "designer"


def test_external_thread_switch_and_zmq_roundtrip(tmp_path: Path) -> None:
    comms = installed_comms(tmp_path / "wire")
    # ExternalThread with no prior model switches to native in place.
    comms.registry.declare(
        ExternalThread("cli-plain", frozenset({"comms"}), Checkout(tmp_path)),
        NoBridgeThreadStatus(),
    )
    switched = invoke_tool(
        comms,
        "comms_model",
        {"thread": "cli-plain", "model": "anthropic/claude-opus-4-6"},
        caller=HumanCaller(),
    )
    assert switched["thread"] == "cli-plain"
    assert "forked_from" not in switched
    assert isinstance(comms.registry.require("cli-plain"), NativeThread)

    # ExternalThread carrying a saved provider model forks on cross-provider switch over ZMQ.
    comms.registry.declare(
        ExternalThread(
            "cli-with-model",
            frozenset({"comms"}),
            Checkout(tmp_path),
            model=DeclaredModel("anthropic/claude-opus-4-6"),
        ),
        NoBridgeThreadStatus(),
    )
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    port = port if port < 60000 else 17795
    config = CommsZMQConfig.for_root(comms.root, port=port)
    server = CommsZMQServer(
        comms, port=port, transport_mode=TransportMode.IPC, config=config
    )
    stop = threading.Event()
    started = threading.Event()

    def _run() -> None:
        server.start()
        started.set()
        try:
            while server.is_running() and not stop.is_set():
                server.process_messages()
                time.sleep(0.005)
        finally:
            server.stop()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert started.wait(timeout=5.0)
    client = CommsZMQClient(
        comms.root, port=port, transport_mode=TransportMode.IPC, config=config
    )
    try:
        assert client.connect_existing(timeout=3.0) is True
        result = client.call(
            CommsModelTool(
                thread=NamedSubject("cli-with-model"),
                model=ChosenModel("openai-codex/gpt-5.6-sol"),
            )
        )
        assert isinstance(result, ModelChanged)
        assert result.thread == "cli-with-model-openai-codex"
        assert result.forked_from == "cli-with-model"
        assert result.model == DeclaredModel("openai-codex/gpt-5.6-sol")
    finally:
        client.disconnect()
        stop.set()
        thread.join(timeout=3.0)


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


def test_the_owners_pick_of_a_harness_model_starts_one_session_and_leaving_it_stops_it(
    tmp_path: Path, monkeypatch,
) -> None:
    """A CLI harness is a provider: picking its model for a thread on another provider forks,
    as any pick across providers does, and the harness starts one session as the fork, which
    records the harness's model. Within the harness a pick switches the session to the new
    model; plain CLI inbox leaves the harness and stops it; a native pick forks again and
    leaves the session running."""
    sessions = RecordedSessions(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(
        NativeThread("designer", frozenset({"comms"}), Checkout(tmp_path),
                     model=DeclaredModel("anthropic/claude-sonnet-4-5")),
        StoppedThreadStatus(),
    )
    def pick(model: str) -> dict:
        return invoke_tool(comms, "comms_model", {"thread": "designer", "model": model},
                           caller=HumanCaller())

    forked = pick("claude_code:opus")
    assert forked["forked_from"] == "designer"
    fork = comms.registry.require(forked["thread"])
    assert isinstance(fork, ExternalThread)
    assert fork.model == HarnessThreadModel("claude_code:opus")
    assert fork.model.harness is ClaudeCodeHarness
    assert comms.registry.require("designer").model == DeclaredModel("anthropic/claude-sonnet-4-5")
    assert sessions.running == {fork.name: ("opus", tmp_path)}

    def pick_on_fork(model: str) -> dict:
        return invoke_tool(comms, "comms_model", {"thread": fork.name, "model": model},
                           caller=HumanCaller())

    assert pick_on_fork("claude_code:opus")["thread"] == fork.name
    assert sessions.starts == 1
    assert pick_on_fork("claude_code:sonnet")["thread"] == fork.name
    assert sessions.running == {fork.name: ("sonnet", tmp_path)}

    native = pick_on_fork("anthropic/claude-opus-4-6")
    assert native["forked_from"] == fork.name
    assert isinstance(comms.registry.require(native["thread"]), NativeThread)
    assert sessions.running == {fork.name: ("sonnet", tmp_path)}

    pick_on_fork("cli-inbox")
    assert comms.registry.require(fork.name).model == CliInboxThreadModel()
    assert sessions.running == {}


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
        invoke_tool(comms, "comms_model", {"thread": "designer", "model": "claude_code:opus"},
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


def test_plain_cli_inbox_leaves_a_harness_model_and_stops_its_session(tmp_path: Path, monkeypatch) -> None:
    """The 2026-11-30 live pick: an owner's `cli-inbox` edit on a thread running OpenCode
    answered without error, kept `opencode:…` stored and left OpenCode running (claude-toad).
    Picking plain CLI inbox leaves the harness; a native thread still keeps the model it
    remembers for switching back."""
    sessions = RecordedSessions(monkeypatch)
    without_pi_discovery(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    declare_native(comms, tmp_path, "designer", "reviewer")

    def owner_picks(thread: str, model: str) -> None:
        invoke_tool(comms, "comms_target_edit",
                    {"edit": FieldCodec.encode(configure_edit(tmp_path, thread, model=model))},
                    caller=HumanCaller())

    owner_picks("designer", "claude_code:opus")
    assert sessions.running == {"designer-claude_code": ("opus", tmp_path)}
    owner_picks("designer-claude_code", "cli-inbox")
    assert comms.registry.require("designer-claude_code").model == CliInboxThreadModel()
    assert sessions.running == {}

    owner_picks("reviewer", "cli-inbox")
    assert comms.registry.require("reviewer").model == DeclaredModel("anthropic/claude-sonnet-4-5")
    assert comms.registry.require("reviewer").catalog_model(UndeclaredModel()).to_wire() == "cli-inbox"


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
                            {"thread": "reviewer", "model": "openai-codex/gpt-5.6-sol"},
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
        invoke_tool(comms, "comms_model", {"thread": "cli", **setting}, caller=HumanCaller())
    assert comms.registry.require("cli") == declared
