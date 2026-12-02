"""A Claude Code session's subagents, followed from the transcripts Claude writes beside the
session's own: `<session>/subagents/agent-<id>.jsonl`, with `agent-<id>.meta.json` beside it.

Claude Code raises no SubagentStart hook for a background subagent, and none of its tool events
reach the hooks either, so the transcript directory is the one signal that names every subagent.
Each one becomes its parent's in-turn fork for as long as it works, its transcript is published
as that fork's, and it is archived once its meta reports it finished.
"""
from __future__ import annotations

import asyncio
from collections.abc import Iterable
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from agent_comms.cli_bridges.claude_transcript import (
    FollowsClaudeTranscript,
    RecentClaudeWindow,
    SubagentMeta,
)
from agent_comms.comms import Comms
from agent_comms.execution.turn_phase import ModelWaitPhase
from agent_comms.messaging.watched import Watched
from agent_comms.storage.native_changes import ChangeSource, FileSource, SourceChanges, WrittenFilesSource
from agent_comms.transcript.transcript_publication import PublishesToBus
from agent_comms.transport.tool_caller import ForkCaller
from agent_comms_hooks import SubagentId


@dataclass
class SubagentStops(RecentClaudeWindow):
    """The stops Claude Code reports for the session's background agents in the session's own
    transcript, newest per Agent call: read from the session's recent window, then as the
    transcript grows. Only lines naming a tool call are decoded."""

    source: Path
    stops: dict[str, float] = field(default_factory=dict)
    read_to: int = -1

    def stopped_since(self, tool_use: str, since: float) -> bool:
        """Whether the agent ``tool_use`` started stopped after ``since``."""
        self.read()
        return tool_use in self.stops and self.stops[tool_use] >= since

    def read(self) -> None:
        with self.source.open('rb') as stream:
            end = stream.seek(0, 2)
            start = self.history_start(stream, end) if self.read_to < 0 else self.read_to
            for offset, raw in self.complete_lines(stream, start, end):
                if self.NAMES_A_CALL in raw:
                    for stop in self.decode_line(raw, offset).subagent_stops():
                        self.stops[stop.tool_use] = max(stop.at, self.stops.get(stop.tool_use, stop.at))
            self.read_to = stream.tell()

    NAMES_A_CALL = b'<tool-use-id>'


@dataclass
class ParentSession:
    """The bound Claude session a subagent works inside: its bus, its thread, and the stops
    Claude Code reports in its transcript."""

    comms: Comms
    parent: str
    session_stops: SubagentStops


@dataclass
class FollowedSubagent(ParentSession, FollowsClaudeTranscript, PublishesToBus):
    """One subagent of a bound Claude session: its fork's start, its transcript published as
    the fork's, and its fork archived once Claude Code reports it stopped."""

    source: Path

    @property
    def agent(self) -> SubagentId:
        return SubagentId.of_transcript(self.source)

    @property
    def transcript_thread(self) -> str:
        return self.agent.fork

    @property
    def meta_path(self) -> Path:
        return self.source.with_suffix('.meta.json')

    def meta(self) -> SubagentMeta:
        return SubagentMeta.model_validate_json(self.meta_path.read_bytes())

    def transcript_source(self) -> Path:
        return self.source

    def change_sources(self) -> tuple[ChangeSource, ...]:
        return (*super().change_sources(), FileSource(self.meta_path),
                FileSource(self.session_stops.source))

    def owes(self) -> bool:
        """Whether its own transcript still owes its next record. One Claude Code has not yet
        written a deciding record to is starting, and owes its first."""
        if not self.source.is_file():
            return True
        with self.source.open('rb') as stream:
            for offset, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                for progress in self.decode_line(raw, offset).subagent_progress():
                    return bool(progress.owing())
        return True

    def follows(self) -> bool:
        """Working: its meta is not finished, its own transcript owes its next record, and the
        session reports no stop of it since its meta was last written (a resume rewrites it).
        A stopped subagent whose meta stays unfinished (killed, failed, the session interrupted)
        is stopped by either of the last two."""
        meta = self.meta()
        return (not meta.finished and self.owes() and not self.session_stops.stopped_since(
            meta.tool_use, self.meta_path.stat().st_mtime))

    async def run(self) -> None:
        fork = ForkCaller(self.agent.fork)
        await self.once_available('Subagent start', partial(
            self.comms.bus.when_open, partial(fork.started, self.comms, self.parent, ModelWaitPhase())))
        await self.publish_transcript()
        await self.once_available('Subagent answer', partial(
            self.comms.bus.when_open, partial(fork.answered, self.comms)))


@dataclass
class SubagentDirectory(ParentSession):
    """Where a bound Claude session's subagents appear. Each written meta file is judged when
    it is written and when the bridge starts: a working subagent not yet followed is followed
    until it stops, and one that stopped while nothing followed it has its fork archived. Only
    completed writes wake the directory, so a running subagent appending to its transcript
    costs it nothing."""

    directory: Path
    following: set[Path] = field(default_factory=set)

    PATTERN = 'agent-*.meta.json'

    @classmethod
    def of_session(cls, comms: Comms, parent: str, transcript: Path) -> SubagentDirectory:
        return cls(comms, parent, SubagentStops(transcript), transcript.with_suffix('') / 'subagents')

    def every_meta(self) -> Iterable[Path]:
        return self.directory.glob(self.PATTERN)

    def changed_metas(self, changes: SourceChanges) -> Iterable[Path]:
        """The meta files this cut names; a cut that lost events names none exactly, so every
        meta file is read again."""
        if not changes.complete:
            return self.every_meta()
        return (path for path in changes.events if path.match(self.PATTERN))

    def subagents(self, metas: Iterable[Path]) -> tuple[FollowedSubagent, ...]:
        """The subagents of these metas that nothing follows now."""
        return tuple(
            FollowedSubagent(self.comms, self.parent, self.session_stops,
                             meta.with_name(meta.name.removesuffix('.meta.json') + '.jsonl'))
            for meta in metas if meta not in self.following)

    async def followed(self, subagent: FollowedSubagent) -> None:
        try:
            await subagent.run()
        finally:
            self.following.discard(subagent.meta_path)

    async def take(self, tasks: asyncio.TaskGroup, metas: Iterable[Path]) -> None:
        """Each working subagent is followed; one that stopped before anything followed it (a
        bridge restarted, or a fork a hook joined) has its fork archived if it has one."""
        found = self.subagents(metas)
        working = tuple(subagent for subagent in found if subagent.follows())
        for subagent in working:
            self.following.add(subagent.meta_path)
            tasks.create_task(self.followed(subagent))
        await self.comms.bus.when_open(partial(
            ForkCaller.answered_while_unfollowed, self.comms,
            tuple(ForkCaller(subagent.agent.fork) for subagent in found if subagent not in working)))

    async def follow(self) -> None:
        async with (asyncio.TaskGroup() as tasks,
                    aclosing(Watched.watch_sources(WrittenFilesSource(self.directory))) as changes):
            await anext(changes)
            metas: Iterable[Path] = self.every_meta()
            while True:
                await self.take(tasks, metas)
                metas = self.changed_metas((await anext(changes)).observed)
