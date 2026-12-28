from __future__ import annotations

import time
from dataclasses import dataclass

from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.nominal.compact_text import CompactText
from agent_comms.registry.activity import ActivityState


@dataclass(frozen=True)
class ThreadActivityRow(CompactText):
    thread: str
    state: ActivityState
    detail: str
    ts: float

    def compact_text(self) -> str:
        return " · ".join(part for part in (
            self.thread, self.state.value, self.detail,
            time.strftime("%H:%M", time.localtime(self.ts))) if part)


@dataclass(frozen=True)
class ActiveStatusResult(CliResult):
    status: tuple[ThreadActivityRow, ...]

    def compact_text(self) -> str:
        return "\n".join(row.compact_text() for row in self.status) or "No thread is active."


@dataclass(frozen=True, kw_only=True)
class StatusCliCommand(CliCommand):
    help = "Live activity: what each thread is doing right now"

    def apply(self, ctx: CliBus) -> CliResult:
        snapshot = ctx.registry.snapshot()
        running = snapshot.active_threads(snapshot.active_candidates())
        activities = ctx.agents.all_activity(running, snapshot=snapshot)
        return ActiveStatusResult(tuple(
            ThreadActivityRow(thread, activity.state, activity.detail, activity.timestamp)
            for thread, activity in sorted(activities.items())))
