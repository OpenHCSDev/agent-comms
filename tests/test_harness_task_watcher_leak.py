from __future__ import annotations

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
