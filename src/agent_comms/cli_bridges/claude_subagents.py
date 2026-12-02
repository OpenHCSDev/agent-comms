"""A Claude Code session's subagents, followed from the transcripts Claude writes beside the
session's own: `<session>/subagents/agent-<id>.jsonl`, with `agent-<id>.meta.json` beside it.

Claude Code raises no SubagentStart hook for a background subagent, and none of its tool events
reach the hooks either, so the transcript directory is the one signal that names every subagent.
Each one becomes its parent's in-turn fork for as long as it works, its transcript is published
as that fork's, and it is archived once its meta reports it finished.
"""
from __future__ import annotations

import asyncio
import json
import math
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import ClassVar

from agent_comms.cli_bridges.claude_protocol import (
    ClaudeRecord,
    ClaudeSession,
    NoSubagentNotice,
    SubagentNotice,
    TimedWords,
)
from agent_comms.cli_bridges.claude_transcript import (
    FollowsClaudeTranscript,
    RecentClaudeWindow,
    SubagentMeta,
)
from agent_comms.cli_bridges.runtime_updates import MessagingOutput, RuntimeUpdate, ThreadOutput
from agent_comms.cli_bridges.shared import PassedOnFrame
from agent_comms.comms import Comms
from agent_comms.execution.turn_phase import ModelWaitPhase
from agent_comms.messaging.watched import Watched
from agent_comms.nominal.field_codec import TimestampText
from agent_comms.storage.native_changes import ChangeSource, FileSource, SourceChanges, WrittenFilesSource
from agent_comms.transcript.transcript_publication import PublishesToBus
from agent_comms.transport.tool_caller import ForkCaller
from agent_comms_hooks import SubagentId


@dataclass
class SubagentOutput(MessagingOutput):
    """Where a followed subagent's transcript lands: its fork's transcript, and, recorded where
    the fork and its session talk, the words Claude Code passed between them."""

    @property
    def session(self) -> str:
        return self.messaging.registry.require(self.activity_thread).teammate()

    def record_from_session(self, words: TimedWords) -> None:
        """What the session said to the fork. A copy of a message the session was shown for
        the fork, forwarded as that message asked, is that message: it is not recorded again."""
        fork = self.activity_thread
        if any(message.target == fork for message in self.messaging.bus.bus.messages_for_references(
                PassedOnFrame.forwarded(words.text))):
            return
        self.messaging.record_delivered(self.session, fork, words.text, words.at)

    def record_answer(self, words: TimedWords) -> None:
        """The fork's answer, which Claude Code already handed to its session."""
        self.messaging.record_delivered(self.activity_thread, self.session, words.text, words.at)


@dataclass(frozen=True)
class SessionSaid(RuntimeUpdate):
    """Words a subagent's transcript shows its session gave it: its task or a later message."""

    words: TimedWords

    def publish(self, output: SubagentOutput) -> None:
        output.record_from_session(self.words)


@dataclass(frozen=True)
class SubagentAnswered(RuntimeUpdate):
    """The answer a subagent's transcript ends with once it has stopped."""

    words: TimedWords

    def publish(self, output: SubagentOutput) -> None:
        output.record_answer(self.words)


@dataclass
class SubagentNotices(RecentClaudeWindow):
    """What Claude Code reports on the session's background agents in the session's own
    transcript, the newest notice per Agent call: read from the session's recent window, then
    as the transcript grows. Only lines naming a tool call are decoded."""

    source: Path
    notices: dict[str, SubagentNotice] = field(default_factory=dict)
    read_to: int = -1

    def latest_since(self, tool_use: str, since: float) -> SubagentNotice | NoSubagentNotice:
        """The newest notice on the agent ``tool_use`` started, if it came after ``since``."""
        self.read()
        latest = self.notices.get(tool_use, NoSubagentNotice())
        return latest if latest.at >= since else NoSubagentNotice()

    def read(self) -> None:
        with self.source.open('rb') as stream:
            end = stream.seek(0, 2)
            start = self.history_start(stream, end) if self.read_to < 0 else self.read_to
            for offset, raw in self.complete_lines(stream, start, end):
                if self.NAMES_A_CALL in raw:
                    for notice in self.decode_line(raw, offset).subagent_notices():
                        self.notices[notice.tool_use] = max(
                            (notice, self.notices.get(notice.tool_use, NoSubagentNotice())),
                            key=lambda kept: kept.at)
            self.read_to = stream.tell()

    NAMES_A_CALL = b'<tool-use-id>'


@dataclass
class ParentSession:
    """The bound Claude session a subagent works inside: its bus, its thread, and the stops
    Claude Code reports in its transcript."""

    comms: Comms
    parent: str
    session_notices: SubagentNotices


@dataclass
class FollowedSubagent(ParentSession, FollowsClaudeTranscript, PublishesToBus):
    """One subagent of a bound Claude session: its fork's start, its transcript published as
    the fork's, and its fork archived once Claude Code reports it stopped."""

    source: Path

    output_type: ClassVar[type[ThreadOutput]] = SubagentOutput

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
                FileSource(self.session_notices.source))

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

    def last_written(self) -> float:
        """When its own transcript was last written, by its newest timed record. Claude Code
        writes the session's notice on a turn it ended just after that record, and writes the
        meta after the notice, so the record, not the meta, orders a notice against the run."""
        if not self.source.is_file():
            return -math.inf
        with self.source.open('rb') as stream:
            for _, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                if (stamp := json.loads(raw).get('timestamp')) is not None:
                    return TimestampText.from_text(stamp).at.timestamp()
        return -math.inf

    def follows(self) -> bool:
        """Working, as the newest notice the session has on it since its own transcript was last
        written says: stopped, or waiting on background work of its own. With no such notice
        (it is mid-turn, or resumed after the last one) its meta and its transcript say: an
        unfinished meta and a next record owed. A subagent killed, failed or interrupted with
        the session keeps an unfinished meta, and a notice or its transcript stops it."""
        meta = self.meta()
        return self.session_notices.latest_since(meta.tool_use, self.last_written()).working(
            meta.finished, self.owes)

    def record_updates(self, record: ClaudeRecord, state: ClaudeSession, offset: int,
                       raw: bytes) -> Iterator[RuntimeUpdate]:
        yield from super().record_updates(record, state, offset, raw)
        for words in record.parent_inputs():
            yield SessionSaid(words)

    async def transcript(self) -> AsyncIterator[RuntimeUpdate]:
        """The fork's transcript, then the answer it stopped on, if it answered."""
        async for update in super().transcript():
            yield update
        for words in await asyncio.to_thread(self.final_answer):
            yield SubagentAnswered(words)

    def final_answer(self) -> tuple[TimedWords, ...]:
        """The answer of its newest deciding record, if that record answers: one interrupted, or
        stopped while still owing a call, answered nothing."""
        with self.source.open('rb') as stream:
            for offset, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                record = self.decode_line(raw, offset)
                if progress := record.subagent_progress():
                    return () if any(step.owing() for step in progress) else record.answer()
        return ()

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
    metas: set[Path] = field(default_factory=set)
    """Every meta file this directory has seen written."""

    PATTERN = 'agent-*.meta.json'

    @classmethod
    def of_session(cls, comms: Comms, parent: str, transcript: Path) -> SubagentDirectory:
        return cls(comms, parent, SubagentNotices(transcript), transcript.with_suffix('') / 'subagents')

    def every_meta(self) -> Iterable[Path]:
        self.metas.update(found := tuple(self.directory.glob(self.PATTERN)))
        return found

    def changed_metas(self, changes: SourceChanges) -> Iterable[Path]:
        """The metas of the subagents this cut wrote, by their meta or their transcript: a
        resume rewrites the meta before the prompt that resumes the transcript, so the
        transcript's write is when a resumed subagent first reads as working. A transcript
        whose meta was never written names no subagent yet. A cut that lost events names none
        exactly, so every meta file is read again."""
        if not changes.complete:
            return self.every_meta()
        written = {path for path in changes.events if path.match(self.PATTERN)}
        self.metas.update(written)
        return written | {meta for path in changes.events if path.match(self.TRANSCRIPTS)
                          for meta in (path.with_suffix('.meta.json'),) if meta in self.metas}

    TRANSCRIPTS = 'agent-*.jsonl'

    def subagents(self, metas: Iterable[Path]) -> tuple[FollowedSubagent, ...]:
        """The subagents of these metas that nothing follows now."""
        return tuple(
            FollowedSubagent(self.comms, self.parent, self.session_notices,
                             meta.with_name(meta.name.removesuffix('.meta.json') + '.jsonl'))
            for meta in metas if meta not in self.following)

    async def followed(self, subagent: FollowedSubagent) -> None:
        try:
            await subagent.run()
        finally:
            self.following.discard(subagent.meta_path)

    async def take(self, tasks: asyncio.TaskGroup, metas: Iterable[Path]) -> None:
        """Each subagent that works, or whose fork still works though the subagent stopped
        while nothing followed it (a bridge restarted, or a hook joined it), is followed: its
        transcript is read up to its end, its answer recorded and its fork archived."""
        for subagent in self.subagents(metas):
            if subagent.follows() or await self.comms.bus.when_open(
                    partial(ForkCaller(subagent.agent.fork).working, self.comms)):
                self.following.add(subagent.meta_path)
                tasks.create_task(self.followed(subagent))

    async def follow(self) -> None:
        async with (asyncio.TaskGroup() as tasks,
                    aclosing(Watched.watch_sources(WrittenFilesSource(self.directory))) as changes):
            await anext(changes)
            metas: Iterable[Path] = self.every_meta()
            while True:
                await self.take(tasks, metas)
                metas = self.changed_metas((await anext(changes)).observed)
