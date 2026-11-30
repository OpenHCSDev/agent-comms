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

from agent_comms.cli_verbs.cli_command import TargetEdit
from agent_comms.cli_verbs.configure import ConfigureCliCommand
from agent_comms.config_options import DiscoveredModels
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
from agent_comms.pi_native_backend import PiNativeBackend
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_model import (
    CliInboxSelection,
    CliInboxThreadModel,
    DeclaredModel,
    HarnessThreadModel,
    ModelSelection,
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
from agent_comms.transport.tools.commands import CommsModelTool, ModelChanged, NamedSubject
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

    assert ModelSelection.crosses_provider_values(
        "anthropic/claude-opus-4-6", "openai-codex/gpt-5.6-sol"
    )
    assert not ModelSelection.crosses_provider_values(
        "anthropic/claude-sonnet-4-5", "anthropic/claude-opus-4-6"
    )
    assert not ModelSelection.crosses_provider_values(
        "anthropic/claude-opus-4-6", CliInboxSelection.wire_value
    )
    assert not ModelSelection.crosses_provider_values("", "anthropic/claude-opus-4-6")

    catalog = ModelSelection.provider_catalog_choices()
    values = {choice.value for choice in catalog}
    assert "antigravity/gemini-4-neon" in values
    assert CliInboxSelection.wire_value in values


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
    """One inbox: a CLI harness's model is one more pick. The thread keeps its identity on the
    CLI inbox, records the harness's model, and the harness starts one session as that thread;
    moving the thread back to a native model stops it."""
    sessions = RecordedSessions(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    comms.registry.declare(
        NativeThread("designer", frozenset({"comms"}), Checkout(tmp_path),
                     model=DeclaredModel("anthropic/claude-sonnet-4-5")),
        StoppedThreadStatus(),
    )
    assert "claude_code:opus" in {choice.value for choice in ModelSelection.provider_catalog_choices()}

    def pick(model: str) -> dict:
        return invoke_tool(comms, "comms_model", {"thread": "designer", "model": model},
                           caller=HumanCaller())

    assert pick("claude_code:opus")["thread"] == "designer"
    moved = comms.registry.require("designer")
    assert isinstance(moved, ExternalThread)
    assert moved.model == HarnessThreadModel("claude_code:opus")
    assert moved.model.harness is ClaudeCodeHarness
    assert sessions.running == {"designer": ("opus", tmp_path)}

    pick("claude_code:opus")
    assert sessions.starts == 1

    pick("anthropic/claude-opus-4-6")
    assert isinstance(comms.registry.require("designer"), NativeThread)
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


@pytest.mark.parametrize("model", ["cli-inbox", "claude_code:opus"])
def test_a_thread_with_a_thinking_level_moves_to_a_cli_inbox_model(
    tmp_path: Path, monkeypatch, model: str,
) -> None:
    """A CLI inbox model takes no thinking level, so the thread's stored level has nothing to
    be checked against: Configure moves the thread instead of refusing "high" against an empty
    list of levels."""
    RecordedSessions(monkeypatch)
    without_pi_discovery(monkeypatch)
    comms = installed_comms(tmp_path / "wire")
    declare_native(comms, tmp_path, "designer", thinking_level=HighThinkingLevel)

    invoke_tool(comms, "comms_target_edit",
                {"edit": FieldCodec.encode(configure_edit(tmp_path, "designer", model=model))},
                caller=HumanCaller())
    assert comms.registry.require("designer").catalog_model(UndeclaredModel()).to_wire() == model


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
    assert comms.registry.require("designer").model == HarnessThreadModel("claude_code:opus")
    assert sessions.running == {"designer": ("opus", tmp_path)}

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
    assert sessions.running == {"designer": ("opus", tmp_path)}
    owner_picks("designer", "cli-inbox")
    assert comms.registry.require("designer").model == CliInboxThreadModel()
    assert sessions.running == {}

    owner_picks("reviewer", "cli-inbox")
    assert comms.registry.require("reviewer").model == DeclaredModel("anthropic/claude-sonnet-4-5")
    assert comms.registry.require("reviewer").catalog_model(UndeclaredModel()).to_wire() == "cli-inbox"
