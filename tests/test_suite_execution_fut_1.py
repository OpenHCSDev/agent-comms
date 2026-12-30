"""Consolidated execution behavioral regression suite (10 modules, 28 tests)."""

from __future__ import annotations

import pytest
from acp import RequestError
from acp.schema import ImageContentBlock, PromptResponse, TextContentBlock
from agent_comms.comms import wire
from agent_comms.execution.acp_extension import (
    CompactionCommittedUpdate,
    CompactRequest,
    encode_request,
)
from agent_comms.execution.agent_backend import PlacedCompaction
from agent_comms.execution.pi_counts import PiCount
from agent_comms.execution.session_updates import encode_updates
from python_introspect.nominal.field_codec import FieldCodec
from delivery_owner_fixture import canonical_agent
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from agent_comms.execution.child_process import Platform
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.transport.background_runs import (
    BackgroundRunStore,
    ExitedOutcome,
    HarnessTaskRun,
)
import resource
import subprocess
import sys
from agent_comms.execution.worker import open_every_file_this_host_may_need
import json
from agent_comms.execution.native_arguments import SelectedModel
from agent_comms.execution.native_session_files import (
    NativeAgentSettings,
    set_native_model_context_window,
)
import os
from dataclasses import replace
from agent_comms.comms import Comms
from agent_comms.errors import RelationViolationError
from agent_comms.execution.queued_input import QueuedInput
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from typing import cast
from agent_comms.execution.child_process import ForkedProcessPool, SpawnedHelper
from agent_comms.execution.process_platform import ProcessName
from agent_comms.execution.remote_core_process import RemoteReadProcess
from agent_comms.transport.remote_core import RemoteCoreAccess
import asyncio
from agent_comms.execution.antigravity_acp_process import for_runner
from agent_comms.execution.antigravity_process_pool import retire_account
from agent_comms.execution.native_arguments import AntigravityProvider, ModelProvider
from agent_comms.execution.provider_account import (
    AntigravityAccountStorage,
    ClaudeCodeAccountStorage,
    CodexAccountStorage,
    DEFAULT_PROVIDER_ACCOUNT,
    PiAccountStorage,
    ProviderAccount,
    SignInAction,
    SignOutAction,
)
from agent_comms.installer.cli_model_settings import AntigravityModelSettings, CliModelSettings
from contextlib import nullcontext
from functools import partial
from types import SimpleNamespace
from agent_comms.execution.owner_protocol import OwnerLine
from agent_comms.transport.runtime_server import RuntimeServer, ServedRuntimeRequest
import sqlite3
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
from agent_comms.execution.agent_events import SessionRenamed
from agent_comms.execution.antigravity_acp_events import (
    AcpTurnStreamState,
    AntigravityAcpUpdate,
)
from agent_comms.execution.pi_events import PiEvent


# --- test_acp_compact_command.py ---

PLACED = PlacedCompaction("summary", PiCount.from_wire(1200))


PLACED_REPLY = PromptResponse(
    stop_reason="end_turn",
    field_meta=encode_updates(CompactionCommittedUpdate("summary")),
)


def block(text: str) -> TextContentBlock:
    return TextContentBlock(type="text", text=text)


@pytest.mark.asyncio
async def test_attached_compact_routes_to_owner_not_attached_model(tmp_path, native_runtime_package):
    agent = canonical_agent(wire(tmp_path / "wire"), auto_wake=False)
    calls = []

    class Proxy:
        async def request(self, action, **kwargs):
            calls.append((action, kwargs))
            return FieldCodec.encode(PLACED)

    agent.sessions.proxies["attached"] = Proxy()
    response = await agent.prompt("attached", [block(" ")], _meta=encode_request(CompactRequest()))
    assert response.stop_reason == "end_turn"
    assert response == PLACED_REPLY
    assert calls == [("compact", {"instructions": None})]


@pytest.mark.asyncio
async def test_compact_rejects_multimodal_and_overlong_without_bridge_or_model(
    tmp_path, native_runtime_package
):
    agent = canonical_agent(wire(tmp_path / "wire"), auto_wake=False)
    session = (await agent.new_session(cwd=str(tmp_path / "work"))).session_id
    try:
        with pytest.raises(RequestError) as multimodal:
            await agent.prompt(
                session,
                [
                    block("/compact"),
                    ImageContentBlock(type="image", data="abc", mime_type="image/png"),
                ],
            )
        assert multimodal.value.data == {"reason": "/compact requires one text block."}
        with pytest.raises(ValueError):
            await agent.prompt(session, [block("/compact " + "x" * 2001)])
    finally:
        await agent.shutdown()


# --- test_harness_task_watcher_leak.py ---

@dataclass(frozen=True)
class _StubComms:
    root: Path


def test_harness_task_runs_share_one_host_watcher_thread(tmp_path: Path, monkeypatch) -> None:
    gate = threading.Event()
    wait_calls: list[ProcessIdentity] = []

    def fake_wait(self, processes, timeout):
        wait_calls.extend(processes)
        gate.wait(timeout=5.0)
        return ()

    monkeypatch.setattr(type(Platform.current()), "wait_any_exited", fake_wait)

    store = BackgroundRunStore.of(_StubComms(root=tmp_path))  # type: ignore[arg-type]
    monkeypatch.setattr(BackgroundRunStore, "_tell_records", lambda *args, **kwargs: None)
    host = ProcessIdentity.current()
    thread = RecordedThreadIncarnation(name="agy-pm1", created_at=1.0)

    try:
        for i in range(25):
            run = HarnessTaskRun(
                run_id=f"agy-session-task-{i}",
                thread=thread,
                log=tmp_path / f"task-{i}.log",
                process=host,
                started_at=time.time(),
                task_id=f"task-{i}",
                description=f"task {i}",
            )
            store.observe_running(run)
            if i < 20:
                store.finish_observed(run.run_id, ExitedOutcome(time.time(), 0))

        # Recovering the remaining 5 still-running tasks must also not spawn per-task watchers.
        store.recover()

        deadline = time.time() + 2.0
        while not wait_calls and time.time() < deadline:
            time.sleep(0.01)

        host_threads = [
            t for t in threading.enumerate()
            if t.name == f"background-host-{host.pid}"
        ]
        per_task_threads = [
            t for t in threading.enumerate()
            if t.name.startswith("background-agy-session-task-")
        ]
        assert len(wait_calls) == 1
        assert len(host_threads) == 1
        assert per_task_threads == []
    finally:
        gate.set()


# --- test_host_open_files.py ---

TAKES_ITS_BUDGET = """
import resource
from agent_comms.execution.worker import open_every_file_this_host_may_need

soft_before, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
resource.setrlimit(resource.RLIMIT_NOFILE, (min(1024, hard), hard))
open_every_file_this_host_may_need()
soft_after, hard_after = resource.getrlimit(resource.RLIMIT_NOFILE)
print(soft_after, hard_after)
"""


def test_the_host_raises_its_soft_limit_to_the_hard_limit() -> None:
    """A child starts at the inherited soft limit and ends holding its whole allowance.

    This runs in its own interpreter because the limit is process state: raising it in
    the test runner would leave every later test measuring a budget this one set.
    """
    result = subprocess.run(
        [sys.executable, "-c", TAKES_ITS_BUDGET],
        capture_output=True, text=True, check=True,
    )
    soft, hard = (int(value) for value in result.stdout.split())
    assert soft == hard, "the host kept the soft limit a login shell handed it"
    assert soft > 1024, "a host serving every session needs more than the shell default"


def test_taking_the_budget_twice_changes_nothing() -> None:
    """The second call has nothing left to raise, so it must not lower the first."""
    before = resource.getrlimit(resource.RLIMIT_NOFILE)
    try:
        open_every_file_this_host_may_need()
        open_every_file_this_host_may_need()
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        assert soft == hard
        assert hard == before[1], "the hard limit is the kernel's to lower, not this host's"
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, before)


# --- test_native_agent_settings.py ---

def test_gpt_56_sol_compaction_policy_merges_and_preserves_settings(tmp_path):
    session = tmp_path / "session"
    session.mkdir(mode=0o700)
    agent = session / NativeAgentSettings.directory_name
    agent.mkdir(mode=0o700)
    settings = agent / "settings.json"
    settings.write_text(json.dumps({
        "steeringMode": "all",
        "compaction": {"keepThis": "owned by Pi", "reserveTokens": 1},
    }))
    settings.chmod(0o644)

    assert not NativeAgentSettings.reconcile(
        agent, SelectedModel("openai-codex", "gpt-5.6-sol")
    )
    assert NativeAgentSettings.reconcile(
        agent, SelectedModel("clm-local", "clm")
    )
    assert json.loads(settings.read_text()) == {
        "steeringMode": "all",
        "compaction": {
            "enabled": False,
            "reserveTokens": 1,
            "keepThis": "owned by Pi",
            "modelOverrides": {
                "clm-local/clm": {"reserveTokens": 0, "keepRecentTokens": 0},
            },
        },
    }
    first_revision = settings.stat().st_mtime_ns
    assert not NativeAgentSettings.reconcile(
        agent, SelectedModel("openai-codex", "gpt-5.6-sol")
    )
    assert settings.stat().st_mtime_ns == first_revision


def test_other_models_keep_their_private_settings(tmp_path):
    session = tmp_path / "session"
    session.mkdir(mode=0o700)
    agent = NativeAgentSettings.prepare_directory(
        session, SelectedModel("openai-codex", "gpt-5.5")
    )

    assert not (agent / "settings.json").exists()


def test_model_context_override_preserves_other_route_configuration(tmp_path):
    models = tmp_path / "models.json"
    models.write_text(json.dumps({
        "providers": {
            "openai-codex": {
                "baseUrl": "https://example.invalid",
                "modelOverrides": {"gpt-5.6-sol": {"maxTokens": 128_000}},
            },
        },
    }))

    selected = SelectedModel("openai-codex", "gpt-5.6-sol")
    assert set_native_model_context_window(models, selected, 1_050_000)
    assert json.loads(models.read_text()) == {
        "providers": {
            "openai-codex": {
                "baseUrl": "https://example.invalid",
                "modelOverrides": {
                    "gpt-5.6-sol": {
                        "contextWindow": 1_050_000,
                        "maxTokens": 128_000,
                    },
                },
            },
        },
    }
    assert not set_native_model_context_window(models, selected, 1_050_000)


def test_every_clm_local_model_leaves_compaction_to_its_harness(tmp_path):
    """The CLM reference harness owns a context language model's context; Pi's own
    pre-response check must not decide to compact it, whichever clm-local model runs."""
    for model in ("clm-livectx-iter44-ffc4aab2-q4_k_m.gguf", "any-future-clm.gguf"):
        session = tmp_path / model
        session.mkdir(mode=0o700)
        agent = NativeAgentSettings.prepare_directory(session, SelectedModel("clm-local", model))
        assert json.loads((agent / "settings.json").read_text())["compaction"] == {
            "enabled": False,
            "modelOverrides": {f"clm-local/{model}": {"keepRecentTokens": 0, "reserveTokens": 0}},
        }


def test_a_clm_local_thread_is_dealt_nothing_by_default(tmp_path):
    """No papers, rules or audit for a context language model unless someone turns them on;
    any other model keeps the fleet's default, and a deal already on disk keeps its own."""
    from agent_comms.comms import wire
    from agent_comms.projects.checkouts import Checkout
    from agent_comms.registry.thread_model import DeclaredModel
    from agent_comms.registry.threads import NativeThread
    from agent_comms.team.pi_rule_gate import PiThreadGate
    from agent_comms.team.rule_deal import CompactionDealMode, OffDealMode

    comms = wire(tmp_path)
    clm = NativeThread("clm", frozenset(), Checkout(tmp_path), model=DeclaredModel("clm-local/m.gguf"))
    other = NativeThread("other", frozenset(), Checkout(tmp_path), model=DeclaredModel("openai-codex/gpt-5.6-sol"))
    for thread in (clm, other):
        comms.registry.register(thread)
    assert PiThreadGate.seated(comms, clm).current().mode is OffDealMode
    assert PiThreadGate.seated(comms, other).current().mode is CompactionDealMode


# --- test_owner_lease_on_thread.py ---

@pytest.fixture
def leased(comms: Comms) -> Comms:
    comms.registry.declare(NativeThread(
        "worker", frozenset(), Checkout(comms.root),
        process_identity=ProcessIdentity.capture(os.getpid())))
    return comms


def test_a_queued_input_held_for_the_current_lease_resolves_its_owner(leased: Comms) -> None:
    snapshot = leased.registry.snapshot()
    expected = snapshot.owner_identity("worker")

    name, owner = QueuedInput.owner_in(snapshot, "worker", expected)

    assert name == "worker"
    assert owner.owned_by(snapshot.owner_identity("worker"), snapshot.owner_identity("worker").generation,
                          ProcessIdentity.capture(os.getpid()))


def test_a_queued_input_held_for_an_earlier_lease_is_refused(leased: Comms) -> None:
    snapshot = leased.registry.snapshot()
    current = snapshot.owner_identity("worker")
    stale = replace(current, generation=current.generation - 1)

    with pytest.raises(RelationViolationError, match="Owner lease changed"):
        QueuedInput.owner_in(snapshot, "worker", stale)
    assert not snapshot.require("worker").owned_by(stale, current.generation, ProcessIdentity.capture(os.getpid()))


# --- test_process_names.py ---

def _current_comm() -> tuple[int, str]:
    return os.getpid(), Path("/proc/self/comm").read_text().strip()


def _role_process(module: str, declaration: str) -> subprocess.Popen[str]:
    script = (
        f"from {module} import {declaration}; "
        f"{declaration}.publish(); "
        "import os,time; print(os.getpid(), flush=True); time.sleep(30)"
    )
    return subprocess.Popen(
        (sys.executable, "-c", script),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _assert_role_process(module: str, declaration: str, expected: str) -> None:
    process = _role_process(module, declaration)
    try:
        assert process.stdout is not None
        pid = int(process.stdout.readline())
        assert Path(f"/proc/{pid}/comm").read_text().strip() == expected
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_every_persistent_python_role_publishes_its_real_kernel_name() -> None:
    _assert_role_process(
        "agent_comms.execution.worker.__main__", "CORE_WORKER_PROCESS", "ac-core-worker",
    )
    _assert_role_process("agent_comms.execution.acp", "ACP_PROCESS", "ac-acp")
    _assert_role_process(
        "agent_comms.cli_bridges.model_agent_client",
        "MODEL_AGENT_PROCESS",
        "ac-model-agent",
    )

    with RemoteReadProcess(
        cast(RemoteCoreAccess, None), SpawnedHelper(), max_workers=2,
    ) as reads:
        read_result = reads.submit(_current_comm).result(timeout=30)
    assert read_result[1] == "ac-core-read"

    with ForkedProcessPool(2, ProcessName("ac-test-pool")) as workers:
        result = workers.submit(_current_comm).result(timeout=10)
    assert result[1] == "ac-test-pool"


@pytest.mark.parametrize("value", ("", "sixteen-byte-name", "bad\nname", "bad\0name"))
def test_process_name_rejects_values_the_kernel_cannot_publish_exactly(value: str) -> None:
    with pytest.raises(ValueError):
        ProcessName(value)


# --- test_provider_accounts.py ---

def test_antigravity_account_storage_symlinks_shared_dirs_and_isolates_token(tmp_path: Path) -> None:
    default_home = tmp_path / ".gemini" / "antigravity-cli"
    (default_home / "conversations").mkdir(parents=True)
    (default_home / "brain").mkdir(parents=True)
    (default_home / "settings.json").write_text("{}", encoding="utf-8")
    (default_home / "antigravity-oauth-token").write_text("secret-default", encoding="utf-8")

    default_scope = AntigravityAccountStorage.prepare(DEFAULT_PROVIDER_ACCOUNT, home=tmp_path)
    assert default_scope.arguments == ()
    assert default_scope.environment == {}

    work = ProviderAccount("work")
    work_scope = AntigravityAccountStorage.prepare(work, home=tmp_path)
    assert work_scope.arguments == (
        "--gemini-dir",
        str(tmp_path / ".gemini"),
        "--app-data-dir",
        "antigravity-accounts/work",
    )
    work_dir = tmp_path / ".gemini" / "antigravity-accounts" / "work"
    assert (work_dir / "conversations").is_symlink()
    assert (work_dir / "conversations").resolve() == (default_home / "conversations").resolve()
    assert (work_dir / "brain").is_symlink()
    assert (work_dir / "settings.json").is_symlink()
    assert not (work_dir / "antigravity-oauth-token").exists()

    # Unauthenticated isolated account must not appear until credentials exist
    assert AntigravityAccountStorage.list_accounts(home=tmp_path) == (DEFAULT_PROVIDER_ACCOUNT,)

    # Cleanup removes incomplete sign-in directory
    AntigravityAccountStorage.cleanup_unauthenticated(work, had_credentials=False, home=tmp_path)
    assert not work_dir.exists()

    # Once credentials are written, account appears with its OAuth email label
    AntigravityAccountStorage.prepare(work, home=tmp_path)
    (work_dir / "antigravity-oauth-token").write_text(
        '{"token": "tok", "id_token_email": "work@example.com"}',
        encoding="utf-8",
    )
    accounts = AntigravityAccountStorage.list_accounts(home=tmp_path)
    assert accounts == (DEFAULT_PROVIDER_ACCOUNT, work)
    labels = AntigravityAccountStorage.account_labels(accounts, home=tmp_path)
    assert any(entry.account == work and entry.label == "work@example.com" for entry in labels)
    # Cleanup preserves authenticated directories
    AntigravityAccountStorage.cleanup_unauthenticated(work, had_credentials=False, home=tmp_path)
    assert work_dir.is_dir()


def test_env_directory_account_storages_isolate_credentials(tmp_path: Path) -> None:
    pi_default = tmp_path / ".pi" / "agent"
    pi_default.mkdir(parents=True)
    (pi_default / "models.json").write_text("{}", encoding="utf-8")
    (pi_default / "auth.json").write_text("secret", encoding="utf-8")

    alt = ProviderAccount("alt")
    pi_scope = PiAccountStorage.prepare(alt, home=tmp_path)
    assert pi_scope.environment == {"PI_CODING_AGENT_DIR": str(tmp_path / ".pi" / "accounts" / "alt")}
    assert (tmp_path / ".pi" / "accounts" / "alt" / "models.json").is_symlink()
    assert not (tmp_path / ".pi" / "accounts" / "alt" / "auth.json").exists()

    cc_scope = ClaudeCodeAccountStorage.prepare(alt, home=tmp_path)
    assert cc_scope.environment == {"CLAUDE_CONFIG_DIR": str(tmp_path / ".claude-accounts" / "alt")}

    codex_scope = CodexAccountStorage.prepare(alt, home=tmp_path)
    assert codex_scope.environment == {"CODEX_HOME": str(tmp_path / ".codex-accounts" / "alt")}


def test_antigravity_provider_login_process_passes_account_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    cmd_default, _ = AntigravityProvider.login_process(None, {}, account=DEFAULT_PROVIDER_ACCOUNT, action=SignInAction)
    assert cmd_default[1:] == ("acp", "--login")

    work = ProviderAccount("work")
    cmd_work, _ = AntigravityProvider.login_process(None, {}, account=work, action=SignInAction)
    assert cmd_work[1:3] == ("acp", "--gemini-dir")
    assert "--app-data-dir" in cmd_work
    assert "antigravity-accounts/work" in cmd_work
    assert cmd_work[-1] == "--login"

    cmd_logout, _ = AntigravityProvider.login_process(None, {}, account=DEFAULT_PROVIDER_ACCOUNT, action=SignOutAction)
    assert cmd_logout[1:] == ("logout",)


def test_antigravity_acp_pool_keys_by_runner_and_account_and_retires_selectively(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    class DummyRunner:
        pass

    runner = DummyRunner()
    work = ProviderAccount("work")
    proc_default = for_runner(runner, account=DEFAULT_PROVIDER_ACCOUNT)
    proc_work = for_runner(runner, account=work)
    assert proc_default is not proc_work
    assert for_runner(runner, account=work) is proc_work
    assert "antigravity-accounts/work" in proc_work._command

    retired = asyncio.run(retire_account(work))
    assert retired == 1
    assert for_runner(runner, account=DEFAULT_PROVIDER_ACCOUNT) is proc_default
    assert for_runner(runner, account=work) is not proc_work


def test_cli_model_settings_carries_default_account() -> None:
    assert CliModelSettings().account == DEFAULT_PROVIDER_ACCOUNT
    assert AntigravityModelSettings().account == DEFAULT_PROVIDER_ACCOUNT
    assert AntigravityModelSettings(account=ProviderAccount("backup")).account == ProviderAccount("backup")


# --- test_runtime_server_failure_reply.py ---

class CrashingRequest:
    """The 2026-11-30 worker host: its first decode of a thread raised RuntimeError."""

    holder = SimpleNamespace(selected=nullcontext)

    async def bind(self, server, reader, client):
        raise RuntimeError("dictionary changed size during iteration")


def test_an_unexpected_failure_is_answered(tmp_path: Path, monkeypatch) -> None:
    decode = FieldCodec.decode

    def decoded(target, data, *args, **kwargs):
        return CrashingRequest() if target is ServedRuntimeRequest else decode(target, data, *args, **kwargs)

    monkeypatch.setattr(FieldCodec, "decode", decoded)
    server = SimpleNamespace(clients=SimpleNamespace(disconnect=lambda client: None))
    import tempfile
    _sock_dir = tempfile.TemporaryDirectory(dir="/tmp")
    address = str(Path(_sock_dir.name) / "r.sock")
    loop_errors: list[dict] = []

    async def exchange() -> bytes:
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: loop_errors.append(context))
        listener = await asyncio.start_unix_server(partial(RuntimeServer.handle, server), path=address)
        async with listener:
            reader, writer = await asyncio.open_unix_connection(address)
            writer.write(json.dumps({"request": "any"}).encode() + b"\n")
            await writer.drain()
            line = await reader.readline()
            writer.close()
            await asyncio.sleep(0)
            return line

    line = asyncio.run(exchange())
    assert line, "the connection closed with no reply: the caller's outcome is unknown"
    with pytest.raises(Exception, match="dictionary changed size during iteration"):
        OwnerLine.read(line).reply()
    # The fault stays loud on the server's side too.
    assert any("dictionary changed size" in str(context.get("exception")) for context in loop_errors)


# --- test_runtime_smoke.py ---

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

    package = SimpleNamespace(
        node_environment=lambda env: dict(pi_fallback_env),
        node=lambda script: pi_command,
    )

    agy_cmd, agy_env = AntigravityProvider.login_process(package, base_env)
    assert agy_cmd[1:] == ("acp", "--login")
    assert agy_env == base_env

    for provider_cls in (ConfiguredProvider, AnthropicProvider, OpenAICodexProvider):
        cmd, env = provider_cls.login_process(package, base_env, provider="test")
        assert cmd == pi_command
        assert env["PI"] == "1" and env["AGENT_COMMS_LOGIN_PROVIDER"] == "test"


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


# --- test_thread_rename_action_and_sync.py ---

def test_inbound_pi_and_antigravity_session_rename_events() -> None:
    """Pi session_info_changed and Antigravity session_info_update decode to SessionRenamed."""
    pi_event = PiEvent.from_wire({"type": "session_info_changed", "name": "  Alpha Rename  "})
    assert pi_event.convert() == (SessionRenamed(name="Alpha Rename"),)
    pi_blank = PiEvent.from_wire({"type": "session_info_changed"})
    assert pi_blank.convert() == ()

    state = AcpTurnStreamState()
    acp_events = AntigravityAcpUpdate.decode(
        {"sessionUpdate": "session_info_update", "title": "  Beta Rename  "},
        state,
    )
    assert acp_events == (SessionRenamed(name="Beta Rename", initial_only=True),)
    assert AntigravityAcpUpdate.decode({"sessionUpdate": "session_info_update"}, state) == ()


