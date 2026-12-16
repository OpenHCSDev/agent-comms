"""Claude Code sessions: their stored transcripts, and the live bridge that follows one."""
from __future__ import annotations

import asyncio
from functools import cached_property, partial
from pathlib import Path

from agent_comms.cli_bridges import (
    hook_requests,  # Register the resident event declarations before serving the socket.
)
from agent_comms.cli_bridges.claude_monitor_frames import ClaudeMonitorRoute
from agent_comms.cli_bridges.claude_subagents import FollowedSubagent, SubagentDirectory
from agent_comms.cli_bridges.claude_transcript import FollowsClaudeTranscript, RunningClaude
from agent_comms.cli_bridges.goal_semantics import ClaudeGoalHarness
from agent_comms.cli_bridges.history import ClaudeHistory
from agent_comms.cli_bridges.hook_session import SessionHook
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.cli_bridges.shared import (
    CliBridge,
    LineMonitorBridge,
    MonitorRoute,
    Operation,
    Options,
    Watch,
    run_bridge,
)
from agent_comms_hooks.shell_commands import ConnectCommand


class ClaudeBridge(FollowsClaudeTranscript, ClaudeHistory, LineMonitorBridge, ClaudeMonitorRoute):
    """Follow the Claude session and deliver the original waking HUD through its native frame.

    Packet-owned wake behavior is shared with every bridge; tool-call board reads still derive
    their current undisposed requests from Core rather than keeping another copy here.
    The native frame receives the original message: rewriting its body changes the identity
    the delivery attempt was stored under. Each subagent working in the session's turns is a
    route of its own on this bridge, which its own Monitor attaches to.
    """

    state_directory = Path('.local/state/claude-comms-inbox')
    goal_harness = ClaudeGoalHarness

    @staticmethod
    def conversation_id_of(source: Path) -> str:
        """Claude names its transcript file after the session ID."""
        return source.stem

    @classmethod
    def environment_session(cls) -> str:
        return WatchClaim.environment_session()

    async def watch_operation(self, operation: Watch) -> None:
        state = WatchClaim(self.address.thread).state()
        await asyncio.to_thread(state.rearm, partial(Connect().begin, self))
        await super().watch_operation(operation)

    def transcript_source(self) -> Path:
        return self.options.operation.transcript_source()

    @cached_property
    def subagents(self) -> SubagentDirectory:
        return SubagentDirectory.of_session(self, self.transcript_source())

    def resumable_idle(self, agent_type: str) -> tuple[FollowedSubagent, ...]:
        return self.subagents.resumable_idle(agent_type)

    def fork_route(self, fork: str) -> MonitorRoute:
        """The route of the subagent ``fork`` while this bridge follows it."""
        if fork in self.subagents.following:
            return self.subagents.following[fork]
        return super().fork_route(fork)

    async def publish_transcript(self) -> None:
        """The session's own transcript, and each of its subagents' as that subagent's fork."""
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(super().publish_transcript())
            tasks.create_task(self.subagents.follow())


class Connect(ConnectCommand, Operation[ClaudeBridge]):
    help = "Bind this running Claude session to a bus thread and start its bridge now"

    async def prepare(self, bridge: CliBridge) -> None:
        """Enrolment leaves registration and the durable binding to SessionStart."""

    async def execute(self, bridge: LineMonitorBridge) -> None:
        WatchClaim(bridge.address.thread).enrol(bridge.watch_record(bridge.address))
        SessionHook.current(
            bridge.address.thread, str(RunningClaude(bridge.address.thread).source)
        ).start()
        print('Session bridge running and ready. Run watch under Monitor to receive.', flush=True)


def main() -> None:
    run_bridge(ClaudeBridge, Options.parse(
        __doc__, ClaudeBridge.state_path(), ClaudeBridge))
