"""Consolidated comms behavioral regression suite (2 modules, 4 tests)."""

from pathlib import Path
from agent_comms.comms import client_wire
from agent_comms.installer.practice_fixture import (
    EmptyInboxScenario,
    FixtureRequest,
    ReplacedTargetScenario,
    prepare,
)
import os
import signal
import subprocess
from collections.abc import Iterator
import pytest
from agent_comms.comms import wire
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.registry.activity import ReadyDrainReadiness
from agent_comms.team.standing import UnitDeaf
from test_cli import cli  # noqa: F401  (the installed-root command line fixture)


# --- test_practice_fixture.py ---

def request(tmp_path: Path) -> FixtureRequest:
    return FixtureRequest(tmp_path / "root", tmp_path / "work", "reader", "sender",
                          "target", "replacement", "body")


def test_fixture_uses_real_registry_and_bus(tmp_path):
    fixture = request(tmp_path)
    prepare(fixture, EmptyInboxScenario)
    with client_wire(fixture.root) as comms:
        assert {"reader", "sender"} <= set(comms.registry.all_threads())
        sent = comms.messaging.send("sender", "reader", "hello")
        assert sent.message.message_id
        assert [message.body for message in comms.bus.inbox("reader").page.messages] == ["hello"]


def test_replacement_changes_real_incarnation(tmp_path):
    fixture = request(tmp_path)
    prepare(fixture, ReplacedTargetScenario)
    with client_wire(fixture.root) as comms:
        assert "target" in comms.registry.all_threads()


# --- test_reader_liveness_is_socket.py ---

@pytest.fixture
def bridge_process() -> Iterator[subprocess.Popen]:
    """A real process standing in for the session bridge the registry binds."""
    child = subprocess.Popen(["sleep", "600"])
    try:
        yield child
    finally:
        child.send_signal(signal.SIGCONT)
        child.kill()
        child.wait()


@pytest.fixture
def connected(cli, tmp_path, bridge_process):  # noqa: F811
    """Thread `bridge` bound to the real process, as a connected inbox; `sender` writes."""
    for name in ("bridge", "sender"):
        cli(tmp_path, "register", "--name", name, "--worktree", "/wt")
    with wire(tmp_path).registry.external_process(
            "bridge", ProcessIdentity.capture(bridge_process.pid)):
        yield wire(tmp_path)


def readiness(comms):
    return comms.agents.activity_of("bridge", snapshot=comms.registry.snapshot()).readiness


def test_unread_does_not_mark_a_connected_reader_not_reading(connected):
    connected.messaging.send("sender", "bridge", "waiting to be read")
    # The reader has taken nothing, yet its bridge is bound, so it reads ready, not stalled.
    assert type(readiness(connected)) is ReadyDrainReadiness
    # The unread message is the read receipt's business: it shows in the pending count.
    assert connected.bus.pending_count("bridge") == 1
    assert UnitDeaf.violations(connected) == ()


def test_a_frozen_but_attached_bridge_still_reads_connected(connected, bridge_process):
    os.kill(bridge_process.pid, signal.SIGSTOP)
    connected.messaging.send("sender", "bridge", "probe while frozen")
    # A frozen process whose socket is still bound is not inferred deaf from its unread inbox.
    # The waiting message shows as a pending count, where its sender reads it as unread.
    assert type(readiness(connected)) is ReadyDrainReadiness
    assert connected.bus.pending_count("bridge") == 1
    assert UnitDeaf.violations(connected) == ()


