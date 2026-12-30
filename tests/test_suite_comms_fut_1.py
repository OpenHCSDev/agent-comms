"""Consolidated comms behavioral regression suite (2 modules, 6 tests)."""

from __future__ import annotations

import multiprocessing
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from multiprocessing.context import BaseContext
from pathlib import Path
from concurrency_workers import (
    _claim_thread,
    _register_thread,
    _register_thread_same_tick,
    _send_messages,
    _write_runtime_state,
)
from agent_comms.comms import wire
from agent_comms.messaging.message_page import PageBounds
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import NativeThread
from bus_history import read_history
from conftest import installed_comms
import signal
import time
import pytest
from agent_comms.comms import Comms
from agent_comms.transport.connector import ConnectorServeModelTool, ModelServed
from agent_comms_hooks import ToolRefusedError
from tests.conftest import declare_test_bus


# --- test_concurrency.py ---

def _run_concurrently(
    ctx: BaseContext,
    target: Callable[..., None],
    arguments: Sequence[tuple[object, ...]],
) -> None:
    start = ctx.Event()
    processes = [ctx.Process(target=target, args=(*args, start)) for args in arguments]
    with ExitStack() as running:
        for process in processes:
            process.start()
            running.callback(process.close)
            running.callback(process.join, 5)
            running.callback(process.kill)
        start.set()
        for process in processes:
            process.join(timeout=30)
            assert process.exitcode == 0


class TestConcurrentWire:

    def test_six_spawned_same_tick_owners_register_distinct_incarnations(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "wire"
        installed_comms(root)
        names = [f"worker-{index}" for index in range(6)]
        ctx = multiprocessing.get_context("spawn")
        _run_concurrently(ctx, _register_thread_same_tick, [(str(root), name) for name in names])
        stored = wire(root).registry
        births = [stored.require(name).incarnation.require_recorded() for name in names]
        assert len({birth.wire_birth for birth in births}) == len(names)
        assert len({birth.lookup for birth in births}) == len(names)

    def test_concurrent_senders_preserve_every_message_and_sequence(self, tmp_path: Path) -> None:
        root = tmp_path / "wire"
        comms = installed_comms(root)
        senders = [f"worker-{index}" for index in range(6)]
        for sender in senders:
            comms.registry.declare(NativeThread(name=sender, tags=frozenset(), worktree=Checkout(Path('/tmp'))))

        ctx = multiprocessing.get_context("spawn")
        _run_concurrently(
            ctx,
            _send_messages,
            [(str(root), sender, 40) for sender in senders],
        )

        messages = read_history(wire(root), bounds=PageBounds(limit=len(senders) * 40))
        assert len(messages) == len(senders) * 40
        assert [message.seq for message in messages] == list(range(1, len(messages) + 1))
        assert len({message.body for message in messages}) == len(messages)

    def test_concurrent_snapshot_updates_do_not_lose_peers_or_state(self, tmp_path: Path) -> None:
        root = tmp_path / "wire"
        installed_comms(root)
        names = [f"worker-{index}" for index in range(6)]
        ctx = multiprocessing.get_context("spawn")
        _run_concurrently(
            ctx,
            _register_thread,
            [(str(root), name) for name in names],
        )
        assert set(wire(root).registry.all_threads()) == set(names)

        _run_concurrently(
            ctx,
            _write_runtime_state,
            [(str(root), name) for name in names],
        )
        comms = wire(root)
        assert set(comms.agents.runtime_info.read().observations) == set(names)
        snapshot = comms.registry.snapshot()
        assert set(comms.agents.all_activity(snapshot.threads.values(), snapshot=snapshot)) == set(names)
        ledger = FieldCodec.encode(comms.ledger.read())
        assert {name: ledger[name] for name in names} == {name: "ready" for name in names}

    def test_concurrent_claims_allocate_unique_names(self, tmp_path: Path) -> None:
        root = tmp_path / "wire"
        ctx = multiprocessing.get_context("spawn")
        start = ctx.Event()
        result_queue = ctx.Queue()
        processes = [
            ctx.Process(target=_claim_thread, args=(str(root), result_queue, start))
            for _ in range(6)
        ]
        for process in processes:
            process.start()
        start.set()
        for process in processes:
            process.join(timeout=30)
            if process.is_alive():
                process.terminate()
                process.join()
            assert process.exitcode == 0

        names = {result_queue.get(timeout=5) for _ in processes}
        assert names == {"project", *(f"project-{index}" for index in range(2, 7))}


# --- test_connector_serve_model.py ---

def serve(comms: Comms, **changes: object) -> ModelServed:
    tool = ConnectorServeModelTool(name="rl2", endpoint="http://127.0.0.1:9/v1/chat/completions",
                                   model="rl2", channels="#model_test", **changes)
    result = tool.apply(comms, None)
    assert isinstance(result, ModelServed)
    return result


def registered(comms: Comms, name: str, seconds: float = 30.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if comms.registry.snapshot().taken(name):
            return True
        time.sleep(0.1)
    return False


def test_serve_starts_one_bridge_per_name_and_replace_swaps_it(comms: Comms) -> None:
    declare_test_bus(comms, channels=("model_test",))
    first = serve(comms)
    try:
        assert first.started and first.process.alive()
        assert registered(comms, "rl2"), open(first.log).read()
        assert "model_test" in comms.registry.require("rl2").tags

        kept = serve(comms)
        assert not kept.started and kept.process == first.process

        swapped = serve(comms, replace=True)
        assert swapped.started and swapped.process != first.process
        deadline = time.monotonic() + 10
        while first.process.alive() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not first.process.alive()
    finally:
        for result in (first, ):
            if result.process.alive():
                result.process.signal(signal.SIGTERM)
        latest = ConnectorServeModelTool.live_bridge(comms.root / "model-agents" / "rl2.json")
        if latest is not None:
            latest.signal(signal.SIGTERM)


def test_serve_refuses_a_non_http_endpoint(comms: Comms) -> None:
    with pytest.raises(ToolRefusedError):
        ConnectorServeModelTool(name="rl2", endpoint="file:///etc/passwd", model="rl2").apply(comms, None)


