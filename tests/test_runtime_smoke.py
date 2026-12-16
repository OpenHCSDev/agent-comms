"""Fast, non-destructive runtime smoke checks for family instantiation, native login,
disk-backed Antigravity idle detection, model-picker admission, and can_stop projection."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from agent_comms.execution.queued_input import AcceptedInputCheck
from agent_comms.execution.reservation_rules import ClaimedThreadCheck
from agent_comms.execution.selected.actions import SelectedExistingFileWrite
from agent_comms.execution.selected.write_plan import ExistingFileWriteContent, PlannedWrite
from agent_comms.execution.turn_input_source import OrdinaryOwnerCheck
from agent_comms.registry.registration_change import RegistrationChange, ThreadStatusRecord
from agent_comms.registry.registry_document import RegistryEntry, ResolvedThread
from agent_comms.registry.thread_model import (
    CliInboxThreadModel,
    DeclaredModel,
    UndeclaredModel,
)

from agent_comms.cli_bridges.antigravity_live import (
    AntigravitySummaryDbProbe,
    IdleRunState,
    RunningRunState,
)
from agent_comms.coordination.tables.executions import NoPointedAttempt
from agent_comms.execution.cli_turn import InterruptibleCliTurn, NoCliTurn
from agent_comms.execution.native_arguments import (
    AnthropicProvider,
    AntigravityProvider,
    ConfiguredProvider,
    OpenAICodexProvider,
)
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.runtime_info import AgentRuntimeInfo
from agent_comms.installer.harness_install import (
    AntigravityHarness,
    ClaudeCodeHarness,
    CodexHarness,
    Harness,
    OpenCodeHarness,
    PiHarness,
)
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.projects.checkouts import ScratchCheckout
from agent_comms.registry.model_access import ModelPickAccess, UnsupportedCliModelAccess
from agent_comms.registry.thread_model import CliInboxSelection, CliInboxThreadModel
from agent_comms.registry.threads import ChosenModel, ExternalThread, KeptModel, Thread
from agent_comms.execution.turn_item import NativeTurnId


def test_every_harness_subclass_instantiates_and_publishes_links(tmp_path: Path) -> None:
    for member in Harness.members_with(Harness):
        instance = member(tmp_path)
        assert instance.home == tmp_path
    links = Harness.published_links(tmp_path)
    assert all(link.is_absolute() for link in links)


def test_native_harnesses_admitted_and_tmux_harnesses_excluded() -> None:
    for access in (ModelPickAccess(), UnsupportedCliModelAccess()):
        assert PiHarness.admitted_by(access) is True
        assert AntigravityHarness.admitted_by(access) is True
        assert CodexHarness.admitted_by(access) is True
        assert ClaudeCodeHarness.admitted_by(access) is False
        assert OpenCodeHarness.admitted_by(access) is False


def test_native_provider_login_dispatch() -> None:
    base_env = {"PATH": "/usr/bin"}
    pi_command = ("node", "pi_login_control.mjs")
    pi_fallback_env = {"PI": "1"}

    def pi_login() -> tuple[tuple[str, ...], dict[str, str]]:
        return (pi_command, pi_fallback_env)

    agy_cmd, agy_env = AntigravityProvider.login_process(pi_login, base_env)
    assert agy_cmd[1:] == ("acp", "--login")
    assert agy_env == base_env

    for provider_cls in (ConfiguredProvider, AnthropicProvider, OpenAICodexProvider):
        cmd, env = provider_cls.login_process(pi_login, base_env)
        assert cmd == pi_command
        assert env == pi_fallback_env


def test_antigravity_summary_db_probe_reads_status_without_env_vars(tmp_path: Path) -> None:
    conv_id = "11111111-2222-3333-4444-555555555555"
    transcript = tmp_path / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("", encoding="utf-8")

    db_path = tmp_path / "conversation_summaries.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, status TEXT, summary TEXT)"
        )
        conn.execute(
            "INSERT INTO conversation_summaries (conversation_id, status, summary) VALUES (?, ?, ?)",
            (conv_id, "CASCADE_RUN_STATUS_IDLE", "done"),
        )
        conn.commit()

    probe = AntigravitySummaryDbProbe.from_transcript(transcript)
    assert probe is not None and probe._read_status() is IdleRunState

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE conversation_summaries SET status = ? WHERE conversation_id = ?",
            ("CASCADE_RUN_STATUS_RUNNING", conv_id),
        )
        conn.commit()
    assert probe._read_status() is RunningRunState


def test_cli_inbox_selection_crosses_provider_and_null_member_otherwise() -> None:
    assert CliInboxSelection().provider_name() == "cli-inbox"
    assert ChosenModel("anthropic/claude-opus-4-6").crosses_provider_from(CliInboxThreadModel()) is True
    assert KeptModel().otherwise("fallback") == "fallback"
    assert NoPointedAttempt().otherwise("fallback") == "fallback"


def test_can_stop_turn_respects_cli_interruptibility(tmp_path: Path) -> None:
    native = Thread(name="native-smoke", tags=frozenset(), worktree=ScratchCheckout(tmp_path))
    external = ExternalThread(name="external-smoke", tags=frozenset(), worktree=ScratchCheckout(tmp_path))
    non_interruptible = AgentRuntimeInfo(thread="external-smoke", cli_turn=NoCliTurn(), timestamp=0.0)
    interruptible = AgentRuntimeInfo(
        thread="external-smoke",
        cli_turn=InterruptibleCliTurn(
            owner=ThreadLookup("external-smoke"),
            bridge=ProcessIdentity(pid=1, start_time=1),
            session="s",
            address="http://127.0.0.1:1",
            turn_id=NativeTurnId("t1"),
            opened_at=0.0,
        ),
        timestamp=0.0,
    )
    assert native.can_stop_turn(non_interruptible) is True
    assert external.can_stop_turn(non_interruptible) is False
    assert external.can_stop_turn(interruptible) is True



def test_hoisted_mixins_mro_and_equality() -> None:
    """NRA-extracted shared mixins preserve equality, hashing, repr, and MRO contracts."""
    assert CliInboxThreadModel() == CliInboxThreadModel()
    assert hash(CliInboxThreadModel()) == hash(CliInboxThreadModel())
    assert repr(CliInboxThreadModel()) == "CliInboxThreadModel()"
    assert UndeclaredModel() == UndeclaredModel()
    assert UndeclaredModel() != CliInboxThreadModel()
    assert DeclaredModel("openai/gpt-5") == DeclaredModel("openai/gpt-5")
    assert DeclaredModel("openai/gpt-5") != DeclaredModel("openai/gpt-4")

    assert issubclass(RegistrationChange, ThreadStatusRecord)
    assert issubclass(RegistryEntry, ThreadStatusRecord)
    assert issubclass(ResolvedThread, ThreadStatusRecord)

    assert issubclass(AcceptedInputCheck, ClaimedThreadCheck)
    assert issubclass(OrdinaryOwnerCheck, ClaimedThreadCheck)

    assert issubclass(SelectedExistingFileWrite, ExistingFileWriteContent)
    assert issubclass(PlannedWrite, ExistingFileWriteContent)
