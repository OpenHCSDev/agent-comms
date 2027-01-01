"""Queued owner handoff wakes for registry and allocated queue entries."""

import asyncio
import os
import subprocess
import sys
from contextlib import aclosing
from dataclasses import replace
from pathlib import Path

from python_introspect.nominal.field_codec import FieldCodec

import agent_comms.execution.restart_queue as queue
from agent_comms.cli_verbs.cli_command import TargetBatchResult
from agent_comms.cli_verbs.restore_owner import RestoreOwnerCliCommand
from agent_comms.cli_verbs.target_action import TargetActionCliCommand
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.watched import FileSource
from agent_comms.nominal.field_codec import RestartId
from agent_comms.planning.goal_actions import BlockedGoalAction, SetGoalAction
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from agent_comms.transport.owner_connection import socket_path
from restart_fixture import dead_owner_restart


def test_dead_owner_restart_settles_before_selection_checks(private_comms, dead_owner_restart):
    store = queue.RestartQueue(private_comms.root)
    owner = dead_owner_restart.selection.identity.incarnation.require_recorded()
    with store.writing() as db:
        dead_owner_restart.insert(db)
    store.step(private_comms)
    with store.snapshot() as db:
        assert not store._active(db)
    assert store.history(owner) == [replace(
        dead_owner_restart, state=queue.StaleRestart(reason='Owner process exited'),
    )]


def test_cancel_settles_dead_pending_owner_without_a_watcher(
    private_comms, dead_owner_restart,
):
    store = queue.RestartQueue(private_comms.root)
    owner = dead_owner_restart.selection.identity.incarnation.require_recorded()
    with store.writing() as db:
        dead_owner_restart.insert(db)
    store.cancel(owner)
    with store.snapshot() as db:
        assert not store._active(db)
    assert store.history(owner) == [replace(
        dead_owner_restart, state=queue.StaleRestart(reason='Owner process exited'),
    )]


async def test_restore_owner_keeps_blocked_goal_unchanged(
    private_comms, tmp_path, source_programs, native_runtime_package,
):

    source_programs.bind(tmp_path)
    comms = private_comms
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path)))
    comms.goals.update_goal('worker', SetGoalAction(text='Preserve this blocked task'))
    blocked = comms.goals.update_goal(
        'worker', BlockedGoalAction(block_reason='Await an explicit owner retry'))
    command = TargetActionCliCommand(
        operation=RestoreOwnerCliCommand.declared_name, target=('worker',), project=Checkout(tmp_path))
    result = await asyncio.to_thread(command.apply, comms)
    decoded = FieldCodec.decode(TargetBatchResult, FieldCodec.encode(result))
    assert decoded.exit_code() == 0
    assert decoded.reconnect_targets() == ('worker',)
    pid = comms.registry.require('worker').require_process().pid
    try:
        async with asyncio.timeout(20):
            while not socket_path(comms.root, pid).exists():
                assert comms.registry.require('worker').process_alive
                await asyncio.sleep(0.02)
        assert comms.registry.require('worker').goal == blocked
        repeated = await asyncio.to_thread(command.apply, comms)
        assert repeated.exit_code() == 0
        assert repeated.reconnect_targets() == ('worker',)
        assert comms.registry.require('worker').require_process().pid == pid
        assert comms.registry.require('worker').goal == blocked
    finally:
        await asyncio.to_thread(comms.owners.stop, 'worker')


def test_attempted_and_terminal_records_never_return_to_pending(
    private_comms, dead_owner_restart,
):
    store = queue.RestartQueue(private_comms.root)
    owner = dead_owner_restart.owner
    attempted = replace(dead_owner_restart, state=queue.AttemptingRestart())
    terminal = replace(dead_owner_restart, id=RestartId.mint(),
                       state=queue.UncertainRestart(reason='ambiguous owner restart'))
    with store.writing() as db:
        attempted.insert(db)
        terminal.insert(db)
    store.step(private_comms)
    assert store.cancel(owner) == []
    assert store.history(owner) == [attempted, terminal]
    with store.snapshot() as db:
        assert store._active(db) == [attempted]


async def test_inotify_wakes_for_registry_and_queue_changes(private_comms, dead_owner_restart):
    comms = private_comms
    store = queue.RestartQueue(comms.root)
    sources = (*(FileSource(path) for path in type(comms.registry.store.rows).source_paths(comms.root)),
               *(FileSource(path) for path in type(store).source_paths(comms.root)))
    async with aclosing(Bus.watch_sources(*sources)) as observations:
        await anext(observations)
        comms.registry.declare(NativeThread('wake', frozenset(), Checkout(comms.root)))
        await asyncio.wait_for(anext(observations), 1)
        with store.writing() as db:
            dead_owner_restart.insert(db)
        await asyncio.wait_for(anext(observations), 1)
        assert store.history(dead_owner_restart.owner) == [dead_owner_restart]


def test_restart_watcher_module_settles_refusal_without_duplicate_registration(
    private_comms, dead_owner_restart,
):
    """Launching the watcher via ``python -m`` must never double-import ``restart_queue``
    when a refusal calls ``refusal.queue_state()``."""
    from agent_comms.execution.process_platform import ProcessIdentity

    comms = private_comms
    store = queue.RestartQueue(comms.root)
    live_selection = replace(
        dead_owner_restart.selection,
        process=ProcessIdentity.capture(os.getpid()),
    )
    pending = replace(dead_owner_restart, selection=live_selection)
    with store.writing() as db:
        pending.insert(db)

    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "PYTHONPATH": src_dir}
    result = subprocess.run(
        (sys.executable, "-m", "agent_comms.execution.restart_watcher", str(comms.root)),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f"watcher failed:\nstdout={result.stdout}\nstderr={result.stderr}"
    assert store.history(pending.owner) == [
        replace(
            pending,
            state=queue.StaleRestart(reason="Owner selection changed before restart."),
        )
    ]
