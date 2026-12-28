"""Antigravity sessions: their stored transcripts, and the live bridge that follows one."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from agent_comms.cli_bridges.antigravity_subagents import AntigravityActivityObserver
from agent_comms.cli_bridges.antigravity_transcript import (
    AntigravityTranscriptIdentity,
    RecentAntigravityWindow,
    RunningAntigravity,
)
from agent_comms.cli_bridges.claude_monitor_frames import ClaudeMonitorRoute
from agent_comms.cli_bridges.goal_semantics import AntigravityGoalHarness
from agent_comms.cli_bridges.history import AntigravityHistory
from agent_comms.cli_bridges.runtime_updates import RuntimeUpdate
from agent_comms.cli_bridges.shared import LineMonitorBridge, Options, run_bridge
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.messaging.watched import FileSource


class AntigravityBridge(
    RecentAntigravityWindow,
    AntigravityHistory,
    LineMonitorBridge,
    ClaudeMonitorRoute,
    AntigravityTranscriptIdentity,
):
    """Follow an Antigravity conversation's `transcript.jsonl` and deliver bus messages
    through the shared `LineMonitorBridge` delivery journal."""

    state_directory = Path(".local/state/antigravity-comms-inbox")
    goal_harness = AntigravityGoalHarness

    @classmethod
    def environment_session(cls) -> str:
        active = RunningAntigravity.active()
        return active.conversation_id_of(active.source)

    async def publish_transcript(self) -> None:
        """Follow this session's transcript alongside its background tasks and subagents."""
        source = RunningAntigravity(self.address.thread).source
        observer = AntigravityActivityObserver(
            comms=self.comms,
            parent_thread=self.transcript_thread,
            incarnation=self.comms.registry.require(self.transcript_thread).incarnation,
            parent_transcript=source,
            host_process=ProcessIdentity.current(),
        )
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(super().publish_transcript())
                tasks.create_task(observer.follow())
        finally:
            await observer.close()

    async def transcript(self) -> AsyncIterator[RuntimeUpdate]:
        source = RunningAntigravity(self.address.thread).source
        async for update in self.follow_transcript(
            source, label="Antigravity", change_sources=(FileSource(source),)
        ):
            yield update


def main() -> None:
    run_bridge(
        AntigravityBridge,
        Options.parse(__doc__, AntigravityBridge.state_path(), AntigravityBridge),
    )
