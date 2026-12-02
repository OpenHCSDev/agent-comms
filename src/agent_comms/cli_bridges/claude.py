"""Claude Code sessions: their stored transcripts, and the live bridge that follows one."""
from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path

from agent_comms.cli_bridges import (
    hook_requests,  # Register the resident event declarations before serving the socket.
)
from agent_comms.cli_bridges.claude_protocol import ClaudeMonitorFrame
from agent_comms.cli_bridges.claude_subagents import SubagentDirectory
from agent_comms.cli_bridges.claude_transcript import FollowsClaudeTranscript, RunningClaude
from agent_comms.cli_bridges.goal_semantics import ClaudeGoalHarness
from agent_comms.cli_bridges.history import ClaudeHistory
from agent_comms.cli_bridges.hook_session import SessionHook
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.cli_bridges.shared import Enrol, LineMonitorBridge, Options, Watch, run_bridge
from agent_comms_hooks.shell_commands import ConnectCommand


class ClaudeBridge(FollowsClaudeTranscript, ClaudeHistory, LineMonitorBridge):
    """Follow the Claude session and deliver the original waking HUD through its native frame.

    Packet-owned wake behavior is shared with every bridge; tool-call board reads still derive
    their current undisposed requests from Core rather than keeping another copy here.
    The native frame receives the original message: rewriting its body changes the identity
    the delivery attempt was stored under.
    """

    incoming_frame = ClaudeMonitorFrame
    window_bytes = ClaudeMonitorFrame.BATCH_CHARS * 2
    state_directory = Path('.local/state/claude-comms-inbox')
    goal_harness = ClaudeGoalHarness

    @classmethod
    def environment_session(cls) -> str:
        return WatchClaim.environment_session()

    async def watch_operation(self, operation: Watch) -> None:
        state = WatchClaim(self.address.thread).state()
        await asyncio.to_thread(state.rearm, partial(Connect().begin, self))
        await super().watch_operation(operation)

    def transcript_source(self) -> Path:
        return self.options.operation.transcript_source()

    async def publish_transcript(self) -> None:
        """The session's own transcript, and each of its subagents' as that subagent's fork."""
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(super().publish_transcript())
            tasks.create_task(SubagentDirectory.of_session(
                self.comms, self.transcript_thread, self.transcript_source()).follow())


class Connect(ConnectCommand, Enrol[ClaudeBridge]):
    help = "Bind this running Claude session to a bus thread and start its bridge now"
    reported = 'Session bridge running and ready. Run watch under Monitor to receive.'

    def begin(self, bridge: LineMonitorBridge) -> None:
        """Serve.launch raises unless the started bridge answers its readiness exchange."""
        SessionHook.current(
            bridge.address.thread, str(RunningClaude(bridge.address.thread).source)
        ).start()


def main() -> None:
    run_bridge(ClaudeBridge, Options.parse(
        __doc__, ClaudeBridge.state_path(), ClaudeBridge))
