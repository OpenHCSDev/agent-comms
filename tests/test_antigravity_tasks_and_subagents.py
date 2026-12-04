"""Tests for Antigravity background task tracking in ThreadBranch and subagent fork registration."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from agent_comms.cli_bridges.antigravity_subagents import (
    AntigravityActivityObserver,
    AntigravitySubagentId,
    harness_run_id,
    parse_background_task_end,
    parse_background_task_start,
    parse_subagent_reply_sender,
    parse_subagent_start,
)
from agent_comms.comms import Comms
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import ForkThread, NativeThread
from agent_comms.transport.background_runs import (
    BackgroundRunStore,
    ExitedOutcome,
    HarnessTaskRun,
    KilledOutcome,
    ReturnedOutcome,
    ToldState,
)
from agent_comms.transport.served_tools.served import ServedCommsThreadBranchTool
from agent_comms.transport.tool_caller import PeerCaller


def test_parse_background_task_start_and_end(tmp_path: Path) -> None:
    log_file = tmp_path / "task-971.log"
    start_text = (
        "Tool is running as a background task with task id: "
        "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971\n"
        f"Task logs are available at: file://{log_file}\n"
        "Task Description: pytest tests/qt/test_menu_float.py"
    )
    started = parse_background_task_start(start_text)
    assert started is not None
    assert started.task_id == "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971"
    assert started.log == log_file
    assert started.description == "pytest tests/qt/test_menu_float.py"
    assert started.run_id == harness_run_id(started.task_id)

    finished = parse_background_task_end(
        'Task id "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971" finished with result:\n'
        "Command exited with code 0.\n",
        at=100.0,
    )
    assert finished is not None
    assert finished.task_id == started.task_id
    assert isinstance(finished.outcome, ExitedOutcome)
    assert finished.outcome.code == 0

    returned = parse_background_task_end(
        'Task id "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-971" finished with result:\ndone',
        at=101.0,
    )
    assert returned is not None
    assert isinstance(returned.outcome, ReturnedOutcome)

    canceled = parse_background_task_end(
        'Task id "fe8b1649-98a5-451d-b488-baa889ab0ecc/task-860" was canceled with result:',
        at=102.0,
    )
    assert canceled is not None
    assert isinstance(canceled.outcome, KilledOutcome)


def test_parse_subagent_start_and_reply_sender(tmp_path: Path) -> None:
    sub_transcript = tmp_path / "52633280-3dee-492c-9ed3-6d5f99387472" / ".system_generated" / "logs" / "transcript.jsonl"
    text = (
        "Created the following subagent:\n"
        "{\n"
        '  "conversationId": "52633280-3dee-492c-9ed3-6d5f99387472",\n'
        f'  "logAbsoluteUri": "file://{sub_transcript}",\n'
        '  "workspaceUris": ["file:///tmp/repo"]\n'
        "}\n"
    )
    started = parse_subagent_start(text)
    assert started is not None
    assert started.subagent_id == AntigravitySubagentId("52633280-3dee-492c-9ed3-6d5f99387472")
    assert started.subagent_id.fork == "agy-526332803dee"
    assert started.transcript == sub_transcript

    sender = parse_subagent_reply_sender(
        "[Message] timestamp=2026-12-04T16:30:32Z sender=52633280-3dee-492c-9ed3-6d5f99387472 priority=MESSAGE_PRIORITY_HIGH content=Done"
    )
    assert sender == started.subagent_id
    assert parse_subagent_reply_sender("[Message] timestamp=2026-12-04T16:30:32Z sender=system content=hi") is None


@pytest.mark.asyncio
async def test_antigravity_activity_observer_tracks_background_tasks_in_thread_branch(
    comms: Comms, tmp_path: Path,
) -> None:
    worktree = Checkout(tmp_path)
    parent = comms.threads.claim_thread("agy-parent", tags=frozenset({"comms"}), worktree=worktree)

    parent_transcript = (
        tmp_path
        / "brain"
        / "parent-conv"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    parent_transcript.parent.mkdir(parents=True)
    parent_transcript.write_text("", encoding="utf-8")
    task_log = tmp_path / "brain" / "parent-conv" / ".system_generated" / "tasks" / "task-7.log"
    task_log.parent.mkdir(parents=True)
    task_log.write_text("running...\n", encoding="utf-8")

    observer = AntigravityActivityObserver(
        comms=comms,
        parent_thread=parent.name,
        incarnation=parent.incarnation,
        parent_transcript=parent_transcript,
        host_process=ProcessIdentity.current(),
    )
    observer.observe_tool_output(
        "run_command",
        "Run pytest suite",
        (
            "Tool is running as a background task with task id: parent-conv/task-7\n"
            f"Task logs are available at: file://{task_log}\n"
        ),
    )

    branch = ServedCommsThreadBranchTool(thread=parent.name).apply(comms, PeerCaller(parent.name))
    assert len(branch.background_runs.live) == 1
    run = branch.background_runs.live[0]
    assert isinstance(run, HarnessTaskRun)
    assert run.work == "Run pytest suite"
    assert run.log == task_log

    # Simulate task completion arriving in parent transcript SYSTEM_MESSAGE.
    observer._apply_text(
        '[Message] timestamp=2026-12-04T18:00:00Z sender=parent-conv/task-7 '
        'priority=MESSAGE_PRIORITY_HIGH content=Task id "parent-conv/task-7" finished with result:\n'
        "Command exited with code 0.",
        default_description="",
        at=200.0,
    )

    branch_after = ServedCommsThreadBranchTool(thread=parent.name).apply(
        comms, PeerCaller(parent.name)
    )
    assert branch_after.background_runs.live == ()
    stored = BackgroundRunStore.of(comms).record(run.run_id).read().require_present()
    assert isinstance(stored.state, ToldState)
    assert isinstance(stored.state.outcome, ExitedOutcome)
    assert stored.state.outcome.code == 0
    # Harness owns its own log file; Core must never unlink it.
    assert task_log.is_file()
    await observer.close()


@pytest.mark.asyncio
async def test_antigravity_activity_observer_registers_and_archives_subagent_fork(
    comms: Comms, tmp_path: Path,
) -> None:
    worktree = Checkout(tmp_path)
    parent = comms.threads.claim_thread("openhcs", tags=frozenset({"openhcs"}), worktree=worktree)

    parent_transcript = (
        tmp_path
        / "brain"
        / "a8c7b9d7-b45d-4eb7-ae78-2a58a026c804"
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    parent_transcript.parent.mkdir(parents=True)
    parent_transcript.write_text("", encoding="utf-8")

    sub_id = "2049a1bb-690c-4975-94aa-c27ee34c3f3a"
    sub_transcript = (
        tmp_path
        / "brain"
        / sub_id
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )
    sub_transcript.parent.mkdir(parents=True)
    sub_transcript.write_text(
        json.dumps(
            {
                "step_index": 0,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": "2026-12-04T16:18:55Z",
                "thinking": "Inspecting failure",
                "tool_calls": [{"name": "read_file", "args": {"Path": '"/tmp/foo.py"'}}],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    observer = AntigravityActivityObserver(
        comms=comms,
        parent_thread=parent.name,
        incarnation=parent.incarnation,
        parent_transcript=parent_transcript,
        host_process=ProcessIdentity.current(),
    )
    observer.observe_tool_output(
        "invoke_subagent",
        "Research subagent",
        (
            "Created the following subagent:\n"
            "{\n"
            f'  "conversationId": "{sub_id}",\n'
            f'  "logAbsoluteUri": "file://{sub_transcript}"\n'
            "}\n"
        ),
    )

    fork_name = AntigravitySubagentId(sub_id).fork
    for _ in range(40):
        if fork_name in comms.registry and not comms.registry.status(fork_name).is_archived():
            break
        await asyncio.sleep(0.05)

    assert fork_name in comms.registry
    child = comms.registry.require(fork_name)
    assert isinstance(child, ForkThread)
    assert child.teammate() == parent.name
    assert not comms.registry.status(fork_name).is_archived()

    # Subagent finishes its turn with a reply and no tool_calls.
    with sub_transcript.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": "2026-12-04T16:19:00Z",
                    "content": "Found the root cause.",
                    "tool_calls": [],
                }
            )
            + "\n"
        )

    for _ in range(60):
        if comms.registry.status(fork_name).is_archived():
            break
        await asyncio.sleep(0.05)

    assert comms.registry.status(fork_name).is_archived()
    await observer.close()
