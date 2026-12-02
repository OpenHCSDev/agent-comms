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

from agent_comms.cli_bridges.claude_transcript import FollowsClaudeTranscript, SubagentMeta
from agent_comms.comms import Comms
from agent_comms.execution.turn_phase import ModelWaitPhase
from agent_comms.messaging.watched import Watched
from agent_comms.storage.native_changes import ChangeSource, FileSource, SourceChanges, WrittenFilesSource
from agent_comms.transcript.transcript_publication import PublishesToBus
from agent_comms.transport.tool_caller import ForkCaller
from agent_comms_hooks import SubagentId


@dataclass
class FollowedSubagent(FollowsClaudeTranscript, PublishesToBus):
    """One subagent of a bound Claude session: its fork's start, its transcript published as
    the fork's, and its fork archived once Claude Code reports it finished."""

    comms: Comms
    parent: str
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
        return (*super().change_sources(), FileSource(self.meta_path))

    def follows(self) -> bool:
        return not self.meta().finished

    async def run(self) -> None:
        fork = ForkCaller(self.agent.fork)
        await self.once_available('Subagent start', partial(
            self.comms.bus.when_open, partial(fork.started, self.comms, self.parent, ModelWaitPhase())))
        await self.publish_transcript()
        await self.once_available('Subagent answer', partial(
            self.comms.bus.when_open, partial(fork.answered, self.comms)))


@dataclass
class SubagentDirectory:
    """Where a bound Claude session's subagents appear. A subagent is followed once, from the
    first sight of its written meta file, whether that is the directory's state when the bridge
    starts or a file written while it runs. Only completed writes wake it, so a running
    subagent appending to its transcript costs this directory nothing."""

    comms: Comms
    parent: str
    directory: Path
    followed: set[Path] = field(default_factory=set)

    PATTERN = 'agent-*.meta.json'

    @classmethod
    def of_session(cls, comms: Comms, parent: str, transcript: Path) -> SubagentDirectory:
        return cls(comms, parent, transcript.with_suffix('') / 'subagents')

    def every_meta(self) -> Iterable[Path]:
        return self.directory.glob(self.PATTERN)

    def changed_metas(self, changes: SourceChanges) -> Iterable[Path]:
        """The meta files this cut names; a cut that lost events names none exactly, so every
        meta file is read again."""
        if not changes.complete:
            return self.every_meta()
        return (path for path in changes.events if path.match(self.PATTERN))

    def appeared(self, metas: Iterable[Path]) -> tuple[FollowedSubagent, ...]:
        """Subagents not yet followed, working or already finished."""
        found = tuple(
            FollowedSubagent(self.comms, self.parent,
                             meta.with_name(meta.name.removesuffix('.meta.json') + '.jsonl'))
            for meta in metas if meta not in self.followed)
        self.followed.update(subagent.meta_path for subagent in found)
        return found

    async def take(self, tasks: asyncio.TaskGroup, metas: Iterable[Path]) -> None:
        """Each working subagent is followed; one that finished before it was followed (a
        bridge restarted, or a fork a hook joined) has its fork archived if it has one."""
        found = self.appeared(metas)
        for subagent in found:
            if subagent.follows():
                tasks.create_task(subagent.run())
        await self.comms.bus.when_open(partial(
            ForkCaller.answered_while_unfollowed, self.comms,
            tuple(ForkCaller(subagent.agent.fork) for subagent in found if not subagent.follows())))

    async def follow(self) -> None:
        async with (asyncio.TaskGroup() as tasks,
                    aclosing(Watched.watch_sources(WrittenFilesSource(self.directory))) as changes):
            await anext(changes)
            metas: Iterable[Path] = self.every_meta()
            while True:
                await self.take(tasks, metas)
                metas = self.changed_metas((await anext(changes)).observed)
