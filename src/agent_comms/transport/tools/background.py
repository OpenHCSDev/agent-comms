"""The background run tools: start a shell command detached, and read how runs stand.

The run family, its store and its watcher are agent_comms.transport.background_runs; every
tool's background=true shares them through ServedRequest.started_in_background.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.registry.agent_settings import AgentSettings
from agent_comms.registry.agent_settings_wire import ThreadSettingsScope
from agent_comms.transport.background_runs import (
    TAIL_BYTES,
    BackgroundRun,
    BackgroundRunStarted,
    BackgroundRunStore,
    ShellRun,
)
from agent_comms.transport.request import tool_field
from agent_comms.transport.tool_request import HostThreadTool
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import ToolRefusedError


@dataclass(frozen=True)
class BackgroundRunStatus:
    """One run as its record holds it, and the tail of its output."""

    run: BackgroundRun
    tail: str


@dataclass(frozen=True)
class BackgroundStatusRead(ToolResult):
    """One run, or every run this thread owns."""

    runs: tuple[BackgroundRunStatus, ...]


@dataclass(frozen=True, kw_only=True)
class CommsRunBackgroundTool(HostThreadTool, declared_name="run_background"):
    label = "Run in background"
    description = (
        "Start a shell command detached and return immediately: the turn keeps going while "
        "the command runs. Its output stays on the task's live output surface and owned log. "
        "Completion enters a native session as a task event, not a chat message; external "
        "harnesses receive it through their inbox transport. A bridge restart does not lose "
        "the run or authorize replay of an uncertain completion input. Use background_status "
        "to inspect its state and output."
    )
    thread: Annotated[str, *tool_field("Thread name")]
    command: Annotated[str, *tool_field("Shell command to run detached")]
    cwd: Annotated[
        Path,
        *tool_field(
            "Working directory; relative paths start at the calling thread's launch directory "
            "(default: that directory)"
        ),
    ] = Path()
    seconds: Annotated[
        int,
        *tool_field("Kill the command after this many seconds (0 uses ExecutionSettings default)"),
    ] = 0

    def apply(self, comms, caller) -> BackgroundRunStarted:
        if not self.command.strip():
            raise ToolRefusedError("A background command cannot be empty.")
        incarnation = caller.own_incarnation(comms)
        thread, = comms.registry.snapshot().threads_for(incarnation)
        cwd = (thread.worktree.path / self.cwd).resolve()
        timeout = self.seconds
        if timeout <= 0:
            timeout = AgentSettings.at(comms.root).execution_for(
                ThreadSettingsScope(thread.project_path.name, thread.name)
            ).resolved_background_run_timeout()
        store = BackgroundRunStore.of(comms)
        store.recover()
        return store.start(ShellRun.launched(
            store.log_directory, incarnation, self.command, timeout, cwd=cwd))


@dataclass(frozen=True, kw_only=True)
class CommsBackgroundStatusTool(HostThreadTool, declared_name="background_status"):
    label = "Background status"
    description = (
        "Report where one background run stands (running, ended and how, or told) and the "
        "tail of its log; without run_id, list "
        "every background run the requested thread owns, shell commands and background=true tool calls "
        "alike. This also picks up runs a bridge restart left behind."
    )
    thread: Annotated[str, *tool_field("Thread name")]
    run_id: Annotated[str, *tool_field("Run id from run_background; empty lists all")] = ""
    tail_bytes: Annotated[int, *tool_field("Bytes of log tail to return")] = TAIL_BYTES

    def apply(self, comms, caller) -> BackgroundStatusRead:
        store = BackgroundRunStore.of(comms)
        owner = comms.registry.require(self.thread).incarnation
        if self.run_id:
            runs = store.status_for_run(owner, self.run_id)
        else:
            store.recover()
            store.forget_told()
            runs = store.for_thread(owner)
        return BackgroundStatusRead(runs=tuple(
            BackgroundRunStatus(run, run.tail(self.tail_bytes))
            for run in runs
        ))
