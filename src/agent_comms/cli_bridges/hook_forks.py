"""Genuine in-turn subagents act through their resident session's bound parent."""
from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from agent_comms.cli_bridges.claude_subagents import FollowedSubagent
from agent_comms.cli_bridges.shared import Binding, Send, Watch
from agent_comms.comms import Comms
from agent_comms.execution.turn_phase import ModelWaitPhase, TurnPhase
from agent_comms.messaging.channel_targets import PersonalChannelTarget
from agent_comms.registry.threads import Thread
from agent_comms.transport.tool_caller import ForkCaller, ForkRecordOwed
from agent_comms_hooks import (
    ClaudeSubagentHook,
    ClaudeToolHook,
    ClaudeTranscriptHook,
    SubagentId,
    ToolRefusedError,
)
from agent_comms_hooks.shell_commands import ConnectCommand


@dataclass(frozen=True)
class SubagentActivity(ClaudeSubagentHook):
    """The actual SDK subagent id owns its activity; parent fork provenance is not a rank."""

    def actor(self, comms: Comms, binding: Binding) -> Thread:
        """The bound parent incarnation every event of this subagent acts under."""
        return comms.registry.snapshot().born(binding.owner.require_recorded().lookup)

    def enter(self, comms: Comms, binding: Binding, phase: TurnPhase) -> None:
        """Claude Code does not raise SubagentStart for every agent type (a web-fetch agent's
        first event is its first tool call), so the fork is declared on whichever of its events
        arrives first, under the same parent the start event would have used."""
        ForkCaller(self.agent_id.fork).started(comms, self.actor(comms, binding).name, phase)


@dataclass(frozen=True)
class SubagentHook(SubagentActivity):
    """An SDK subagent retains its parent's transcript and original bound incarnation."""

    agent_type: str

    def register(self, comms: Comms, binding: Binding) -> None:
        """Tell the subagent who it is on comms, how to hear its messages and how to answer."""
        fork = self.agent_id.fork
        parent = self.actor(comms, binding).name
        bridge = ConnectCommand.program.name
        watch = shlex.join((bridge, Watch.command_name(), '--fork', fork))
        send = shlex.join((bridge, Send.command_name(), '--fork', fork, '--to'))
        self.enter(comms, binding, ModelWaitPhase())
        self.warn(
            f"You are {fork} on comms, a subagent of {parent}: a member of"
            f" {PersonalChannelTarget.address(parent)} and of every channel {parent} is in,"
            " with no channel of your own. Arm your inbox now: run `" + watch + "` under your"
            " Monitor tool with its longest timeout, and run it again whenever it ends; until"
            " it runs, messages to you wait. Post and DM as yourself (your parent, a sibling"
            " claude-<id>, a channel) with `" + send + ' TARGET --body "..."`.'
            f" Pass `--fork {fork}` on every agent-comms-team verb; the action keeps your parent"
            " authority and records your own incarnation. Record what you found before stopping.")


@dataclass(frozen=True)
class SubagentStopHook(SubagentHook):
    """The first empty stop is refused; an already refused stop ends the same actual fork."""

    stop_hook_active: bool

    def retire(self, comms: Comms, binding: Binding) -> None:
        comms.registry.snapshot().born(binding.owner.require_recorded().lookup)
        actor = ForkCaller(self.agent_id.fork)
        if self.stop_hook_active:
            actor.end(comms)
            return
        try:
            actor.retire(comms)
        except ForkRecordOwed as refused:
            self.output.line(json.dumps({"decision": "block", "reason": str(refused)}))


class SessionSubagents(ClaudeTranscriptHook):
    """Remaining SDK children retire through their existing caller/lifecycle owner."""

    def subagents(self) -> tuple[SubagentId, ...]:
        directory = Path(self.transcript_path).with_suffix("") / "subagents"
        return tuple(SubagentId.of_transcript(path)
                     for path in sorted(directory.glob("agent-*.jsonl")))

    def end_subagents(self, comms: Comms, binding: Binding) -> str | None:
        comms.registry.snapshot().born(binding.owner.require_recorded().lookup)
        try:
            ForkCaller.end_session(
                comms, tuple(ForkCaller(agent.fork) for agent in self.subagents()))
        except ToolRefusedError as refused:
            return str(refused)
        return None


@dataclass(frozen=True)
class AgentCall(ClaudeToolHook):
    """A call of Claude Code's Agent tool, which starts a subagent of the type it names, with
    the session's subagents an Agent call of that type should resume instead."""

    idle: tuple[FollowedSubagent, ...] = field(default=(), kw_only=True)

    UNNAMED_TYPE: ClassVar[str] = "general-purpose"
    """The type Claude Code starts when the call names none."""

    @property
    def agent_type(self) -> str:
        return self.tool_input.get("subagent_type", self.UNNAMED_TYPE)

    def require_none_idle(self) -> None:
        """A new subagent only while every resumable one of its type is working."""
        if self.idle:
            raise ToolRefusedError("\n".join((
                f"Resume a {self.agent_type} subagent you already have instead of starting"
                " another: none of these is working, and SendMessage continues each with its"
                " context.",
                *(f"- {subagent.resume_line()}" for subagent in self.idle),
                f"Start a new {self.agent_type} subagent only while every one of these works.")))
