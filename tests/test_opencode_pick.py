"""Picking an OpenCode model: the menu reads `opencode models`, and the session the pick starts
attaches to the picked thread, while every other OpenCode session keeps its own thread."""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from agent_comms.cli_bridges.cli_arguments import CliArguments
from agent_comms.cli_bridges.opencode import Attach, AttachedBinding
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.installer.active_route import ActiveRoute
from agent_comms.installer.harness_install import OpenCodeHarness
from agent_comms.registry.thread_model import (
    CliInboxThreadModel,
    HarnessThreadModel,
    ThreadModel,
    ThreadModelChoices,
)


@dataclass(frozen=True)
class RegistryThread:
    """The one field of a registry thread that choosing a session's bus thread reads."""

    model: ThreadModel


def fake_opencode(tmp_path: Path, monkeypatch, listed: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    program = bin_dir / "opencode"
    program.write_text(f"#!/bin/sh\nprintf '{listed}'\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def test_the_menu_offers_what_opencode_models_lists_now(tmp_path: Path, monkeypatch) -> None:
    fake_opencode(tmp_path, monkeypatch, "openai/gpt-5.4\\nopencode/big-pickle\\n")
    offered = {label: model for label, model, _ in
               asyncio.run(ThreadModelChoices.offered_cli_inbox_catalog())}
    assert offered["openai/gpt-5.4 (OpenCode)"] == HarnessThreadModel("opencode:openai/gpt-5.4")
    assert offered["opencode/big-pickle (OpenCode)"] == HarnessThreadModel("opencode:opencode/big-pickle")
    assert offered["Claude Opus (Claude Code)"] == HarnessThreadModel("claude_code:opus")


def test_labelling_and_listing_outside_the_menu_never_run_opencode(tmp_path: Path, monkeypatch) -> None:
    """A form labels every row; a picked OpenCode model labels itself instead of asking."""
    fake_opencode(tmp_path, monkeypatch, "openai/gpt-5.4\\n")
    calls = tmp_path / "calls"
    (tmp_path / "bin" / "opencode").write_text(f"#!/bin/sh\necho x >> {calls}\n")
    picked = HarnessThreadModel("opencode:openai/gpt-5.4")
    assert ThreadModelChoices().label(picked) == "openai/gpt-5.4 (OpenCode)"
    ThreadModelChoices.catalog()
    assert not calls.exists()


def test_a_listing_that_hangs_leaves_the_menu_with_every_other_pick(tmp_path: Path, monkeypatch) -> None:
    fake_opencode(tmp_path, monkeypatch, "")
    (tmp_path / "bin" / "opencode").write_text("#!/bin/sh\nexec sleep 30\n")
    monkeypatch.setattr(OpenCodeHarness, "listing_timeout", 0.2)
    offered = [label for label, _, _ in asyncio.run(ThreadModelChoices.offered_cli_inbox_catalog())]
    assert offered == ["Claude Opus (Claude Code)", "Claude Sonnet (Claude Code)",
                       "Claude Haiku (Claude Code)", "CLI inbox"]


def test_no_opencode_on_the_host_offers_no_opencode_models(monkeypatch) -> None:
    monkeypatch.setattr(OpenCodeHarness, "found", classmethod(lambda cls: False))
    assert asyncio.run(OpenCodeHarness.offered_models()) == ()


def tmux_pids(server: str, *command: str) -> list[int]:
    return [int(pid) for pid in subprocess.run(("tmux", "-L", server, *command), capture_output=True,
                                               text=True, check=True).stdout.split()]


def child_of(pane: int) -> int:
    """The pane's forked child, waited for: right after new-session the pane has not forked."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        found = subprocess.run(("pgrep", "-P", str(pane)), capture_output=True, text=True).stdout.split()
        if found:
            return int(found[0])
        time.sleep(0.02)
    raise AssertionError(f"pane {pane} forked no child within 5 s")


@pytest.fixture
def picked_window(tmp_path: Path, monkeypatch):
    """Thread `planner` on OpenCode: its picked tmux session's first pane is a wrapper shell
    whose child stands in for OpenCode, and a second pane is split into the same window."""
    server = f"comms-test-{tmp_path.name}"
    monkeypatch.setattr(OpenCodeHarness, "tmux", ("tmux", "-L", server))
    try:
        subprocess.run(("tmux", "-L", server, "new-session", "-d", "-s", OpenCodeHarness.session("planner"),
                        "sh", "-c", "sleep 60 & wait"), check=True)
        pane, = tmux_pids(server, "list-panes", "-t", "=comms-planner", "-F", "#{pane_pid}")
        child = child_of(pane)
        subprocess.run(("tmux", "-L", server, "split-window", "-t", "=comms-planner:", "sleep", "60"), check=True)
        split, = set(tmux_pids(server, "list-panes", "-t", "=comms-planner", "-F", "#{pane_pid}")) - {pane}
        threads = {
            "planner": RegistryThread(HarnessThreadModel("opencode:openai/gpt-5.4")),
            "reviewer": RegistryThread(CliInboxThreadModel()),
        }
        yield threads, pane, child, split
    finally:
        subprocess.run(("tmux", "-L", server, "kill-server"), capture_output=True)


NOTHING_READS: frozenset[str] = frozenset()
PLANNER_READ = frozenset({"planner"})


def test_the_first_opencode_in_the_picked_window_attaches_to_the_picked_thread(picked_window) -> None:
    threads, pane, child, _split = picked_window
    assert AttachedBinding.bus_thread(threads, NOTHING_READS, "ses_new", (), pane) == "planner"
    # OpenCode behind a wrapper that does not exec runs as the pane's child.
    assert AttachedBinding.bus_thread(threads, NOTHING_READS, "ses_new", (), child) == "planner"


def test_a_second_opencode_in_the_picked_window_keeps_its_own_thread(picked_window) -> None:
    """Once the picked thread's OpenCode reads it, one started from the agent's shell or in a
    split of the window would make two live sessions of one thread."""
    threads, _pane, child, split = picked_window
    assert AttachedBinding.bus_thread(threads, PLANNER_READ, "ses_child", (), child) == "opencode-ses_child"
    assert AttachedBinding.bus_thread(threads, PLANNER_READ, "ses_split", (), split) == "opencode-ses_split"


def test_an_opencode_opened_by_hand_keeps_its_own_thread(picked_window) -> None:
    threads, _pane, _child, _split = picked_window
    assert AttachedBinding.bus_thread(
        threads, NOTHING_READS, "ses_hand", (), os.getpid()) == "opencode-ses_hand"


def test_a_session_that_has_a_thread_keeps_it_in_the_picked_window(picked_window) -> None:
    threads, pane, _child, _split = picked_window
    assert AttachedBinding.bus_thread(threads, NOTHING_READS, "ses_old", ("reviewer",), pane) == "reviewer"


def test_the_picked_threads_session_reopened_elsewhere_is_its_own_again(picked_window) -> None:
    threads, pane, _child, _split = picked_window
    assert AttachedBinding.bus_thread(
        threads, NOTHING_READS, "ses_was_picked", ("planner",), pane) == "planner"
    assert AttachedBinding.bus_thread(
        threads, NOTHING_READS, "ses_was_picked", ("planner",), os.getpid()) == "opencode-ses_was_picked"


def test_the_first_opencode_prompt_asks_the_model_to_do_nothing() -> None:
    """The plugin's bridge connects the session; told "connect as T", the model ran
    `agent-comms status`, `threads` and `--help` itself on 2026-11-30, sending thread names
    and unread counts to its provider."""
    prompt = OpenCodeHarness.launch("planner", "opencode/free")[-1]
    assert "planner" in prompt and "nothing to do" in prompt
    assert "connect" not in prompt.lower()


def harness_environ(pane: int) -> dict[str, str]:
    """The environment the pane's harness runs with, once the pane has exec'd into it."""
    deadline = time.monotonic() + 5
    while Path(f"/proc/{pane}/cmdline").read_bytes().split(b"\0")[0] != b"sleep":
        assert time.monotonic() < deadline, "the session never reached its harness"
        time.sleep(0.02)
    return dict(entry.split("=", 1) for entry in
                Path(f"/proc/{pane}/environ").read_text().split("\0") if "=" in entry)


def test_a_picked_session_runs_with_its_pickers_declared_variables_and_no_others(
    tmp_path: Path, monkeypatch,
) -> None:
    """A tmux server keeps the environment of whoever started it first. A session the pick
    starts runs with the picker's values of the declared variables, without one the picker
    lacks, and with none of its other variables; no value is ever a tmux argument, which
    every user can read for the server's whole life."""
    server = f"comms-test-{tmp_path.name}"
    monkeypatch.setattr(OpenCodeHarness, "tmux", ("tmux", "-L", server))
    monkeypatch.setattr(OpenCodeHarness, "launch", classmethod(lambda cls, thread, model: ("sleep", "60")))
    monkeypatch.setattr(OpenCodeHarness, "found", classmethod(lambda cls: True))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    try:
        subprocess.run(("tmux", "-L", server, "new-session", "-d", "-s", "first", "sleep", "60"), check=True,
                       env={**os.environ, "XDG_CONFIG_HOME": "/elsewhere", "XDG_DATA_HOME": "/elsewhere"})
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
        monkeypatch.setenv("FAKE_API_KEY", "picker-secret")
        OpenCodeHarness.start("planner", "opencode/free", tmp_path)
        pane, = tmux_pids(server, "list-panes", "-t", "=comms-planner", "-F", "#{pane_pid}")
        environ = harness_environ(pane)
        server_pid, = tmux_pids(server, "display-message", "-p", "#{pid}")
        assert environ["XDG_CONFIG_HOME"] == str(tmp_path)
        assert "XDG_DATA_HOME" not in environ
        assert environ["PATH"].split(os.pathsep)[0] == str(Path.home() / ".local/bin")
        assert environ["PATH"].endswith(os.environ["PATH"])
        assert "FAKE_API_KEY" not in environ
        assert b"picker-secret" not in Path(f"/proc/{server_pid}/cmdline").read_bytes()
        assert not list(tmp_path.glob("comms-session-*"))
        subprocess.run(("tmux", "-L", server, "kill-server"), check=True)
        monkeypatch.setenv("AGENT_COMMS_THREAD", "owner-thread")
        OpenCodeHarness.start("planner", "opencode/free", tmp_path)
        server_pid, = tmux_pids(server, "display-message", "-p", "#{pid}")
        pane, = tmux_pids(server, "list-panes", "-t", "=comms-planner", "-F", "#{pane_pid}")
        environ = harness_environ(pane)
        global_environment = subprocess.run(("tmux", "-L", server, "show-environment", "-g"),
                                            capture_output=True, text=True, check=True).stdout
        assert b"picker-secret" not in Path(f"/proc/{server_pid}/cmdline").read_bytes()
        assert environ["XDG_CONFIG_HOME"] == str(tmp_path)
        for name in ("FAKE_API_KEY", "AGENT_COMMS_THREAD"):
            assert name not in environ
            assert name not in global_environment
    finally:
        subprocess.run(("tmux", "-L", server, "kill-server"), capture_output=True)


def test_an_attach_without_a_root_reads_the_published_bus(tmp_path: Path, monkeypatch) -> None:
    """The plugin passes no root, and a process's root never comes from its environment: the
    bridge died at startup in every OpenCode session (2026-11-30)."""
    monkeypatch.setattr(ActiveRoute, "published_launch", classmethod(
        lambda cls: LaunchRoot.from_path(tmp_path)))
    arguments = CliArguments()
    Attach.from_arguments(arguments)
    assert arguments.root == str(tmp_path)
    arguments.root = "/given"
    Attach.from_arguments(arguments)
    assert arguments.root == "/given"
