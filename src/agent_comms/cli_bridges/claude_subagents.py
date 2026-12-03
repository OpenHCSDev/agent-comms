"""A Claude Code session's subagents, followed from the transcripts Claude writes beside the
session's own: `<session>/subagents/agent-<id>.jsonl`, with `agent-<id>.meta.json` beside it.

Claude Code raises no SubagentStart hook for a background subagent, and none of its tool events
reach the hooks either, so the transcript directory is the one signal that names every subagent.
Each one becomes its parent's in-turn fork for as long as it works, its transcript is published
as that fork's, and it is archived once its meta reports it finished. While it works it is a
route on its session's bridge: its own messages wait there until its own Monitor attaches, and
its own transcript confirms each one it was shown.
"""
from __future__ import annotations

import asyncio
import io
import json
import math
import time
from collections.abc import AsyncIterator, Iterable, Iterator
from datetime import datetime
from contextlib import aclosing
from dataclasses import dataclass, field
from functools import cached_property, partial
from pathlib import Path
from typing import BinaryIO, ClassVar

from agent_comms.cli_bridges.claude_protocol import (
    BackgroundTasks,
    ClaudeMonitorRoute,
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
from agent_comms.cli_bridges.shared import LineMonitorBridge, MonitorIncomingFrame
from agent_comms.comms import Comms
from agent_comms.execution.harness_session import HarnessSession
from agent_comms.execution.turn_phase import ModelWaitPhase
from agent_comms.messaging.message_files import MessageFile
from agent_comms.messaging.message_reference import BridgeBeginning
from agent_comms.messaging.messages import Message
from agent_comms.messaging.watched import ChangeSignal, Watched
from agent_comms.nominal.field_codec import ThreadLookup, TimestampText
from agent_comms.registry.thread_status import HeartbeatThreadStatus
from agent_comms.storage.native_changes import (
    ChangeSource,
    FileSource,
    SourceChanges,
    WrittenFilesSource,
)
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
        """What the session said to the fork through Claude Code itself."""
        self.messaging.record_delivered(self.session, self.activity_thread, words.text, words.at)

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
    transcript, the newest notice per task: read from the session's recent window, then
    as the transcript grows. Only lines naming a tool call are decoded."""

    source: Path
    notices: dict[str, SubagentNotice] = field(default_factory=dict)
    read_to: int = -1

    def latest_since(self, task: str, since: float) -> SubagentNotice | NoSubagentNotice:
        """The newest notice on background task ``task``, if it came after ``since``."""
        self.read()
        latest = self.notices.get(task, NoSubagentNotice())
        return latest if latest.at >= since else NoSubagentNotice()

    def read(self) -> None:
        with self.source.open('rb') as stream:
            end = stream.seek(0, 2)
            start = self.history_start(stream, end) if self.read_to < 0 else self.read_to
            for offset, raw in self.complete_lines(stream, start, end):
                if self.NAMES_A_CALL in raw:
                    for notice in self.decode_line(raw, offset).subagent_notices():
                        self.notices[notice.task] = max(
                            (notice, self.notices.get(notice.task, NoSubagentNotice())),
                            key=lambda kept: kept.at)
            self.read_to = stream.tell()

    NAMES_A_CALL = b'<tool-use-id>'

    def context_start(self) -> float:
        """Where the session's current context begins: its last compaction, or its start. A
        subagent's answer from before it is not in front of the session any more."""
        with self.source.open('rb') as stream:
            return max(self.last_compaction(stream, stream.seek(0, 2)), default=-math.inf)


@dataclass
class ParentSession:
    """The bound Claude session a subagent works inside: the bridge serving it, and the stops
    Claude Code reports in its transcript."""

    session: LineMonitorBridge
    session_notices: SubagentNotices

    @property
    def comms(self) -> Comms:
        return self.session.comms

    @property
    def parent(self) -> str:
        return self.session.transcript_thread


@dataclass
class FollowedSubagent(ParentSession, FollowsClaudeTranscript, ClaudeMonitorRoute):
    """One subagent of a bound Claude session: its fork's start, its transcript published as
    the fork's, its messages delivered to its own Monitor and confirmed by its own transcript,
    and its fork archived once Claude Code reports it stopped. Its attempts are its session
    bridge's, kept under its fork."""

    source: Path
    renewed: tuple[float, int] = (-math.inf, -1)
    """When this follower last renewed its fork's presence, and its transcript's size then."""

    output_type: ClassVar[type[ThreadOutput]] = SubagentOutput
    RENEWAL: ClassVar[float] = HeartbeatThreadStatus.max_age / 2
    """How long the fork goes without its presence renewed: half the heartbeat's lifetime."""

    @property
    def agent(self) -> SubagentId:
        return SubagentId.of_transcript(self.source)

    @property
    def transcript_thread(self) -> str:
        return self.agent.fork

    @cached_property
    def recipient_lookup(self) -> ThreadLookup:
        return self.comms.registry.require(self.agent.fork).incarnation.require_recorded().lookup

    @property
    def delivery_kind(self) -> type[HarnessSession]:
        return self.session.delivery_kind

    def send_command(self) -> tuple[str, ...]:
        return (*self.session.send_command(), '--fork', self.agent.fork)

    def incoming_frame(self, message: Message, files: tuple[MessageFile, ...]) -> MonitorIncomingFrame:
        """A message spoken to the fork (a DM, or an @mention of it) carries the line that answers
        its sender, and a person left unanswered is named again. Any other post in a channel it
        is in reaches it as context: its parent answers the channel."""
        if self.agent.fork in message.addressed_threads():
            return super().incoming_frame(message, files)
        return self.frame_type(message, files)

    @property
    def exports(self) -> Path:
        return self.session.exports / self.agent.fork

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

    def written(self) -> BinaryIO:
        """Its own transcript as written so far. Claude Code writes a subagent's meta before
        its transcript, so one it has not yet created has written nothing: it reads as empty,
        owing its first record, last written never, with no task started and no answer."""
        return self.source.open('rb') if self.source.is_file() else io.BytesIO()

    def written_size(self) -> int:
        with self.written() as stream:
            return stream.seek(0, 2)

    def owes(self) -> bool:
        """Whether its own transcript still owes its next record. One Claude Code has not yet
        written a deciding record to is starting, and owes its first."""
        with self.written() as stream:
            for offset, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                for progress in self.decode_line(raw, offset).subagent_progress():
                    return bool(progress.owing())
        return True

    def last_written(self) -> float:
        """When its own transcript was last written, by its newest timed record. Claude Code
        writes the session's notice on a turn it ended just after that record, and writes the
        meta after the notice, so the record, not the meta, orders a notice against the run."""
        with self.written() as stream:
            for _, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                if (stamp := json.loads(raw).get('timestamp')) is not None:
                    return TimestampText.from_text(stamp).at.timestamp()
        return -math.inf

    def resumable_idle(self, agent_type: str, since: float) -> bool:
        """Whether Claude Code can continue this subagent with SendMessage and it would fit an
        Agent call for ``agent_type``: it has a transcript to resume, a resumed subagent keeps
        the type it started with, it last worked in the session's current context (``since``),
        and it is not working now."""
        return (self.source.is_file() and self.meta().agent_type == agent_type
                and self.last_written() >= since and not self.follows())

    def resume_line(self) -> str:
        """How the session resumes this subagent, and what it was doing."""
        last = datetime.fromtimestamp(self.last_written()).astimezone().strftime('%H:%M')
        return (f'{self.agent.fork} ("{self.meta().description}", last worked {last}):'
                f' SendMessage to: {self.agent}')

    def follows(self) -> bool:
        """Working, as the newest notice the session has on it since its own transcript was last
        written says: stopped, or waiting on background work of its own. With no such notice
        (it is mid-turn, or resumed after the last one) its meta and its transcript say: an
        unfinished meta and a next record owed. A subagent killed, failed or interrupted with
        the session keeps an unfinished meta, and a notice or its transcript stops it."""
        meta = self.meta()
        return self.session_notices.latest_since(self.agent, self.last_written()).working(
            meta.finished, self.owes, self.live)

    def live(self) -> bool:
        """Whether its fork's presence is current, as Core keeps every presence: a heartbeat
        that lapses after HeartbeatThreadStatus.max_age of silence. A fork not yet declared has
        only its transcript's last write to be seen by. A background task of its own still
        running is its work too, whether or not anything renewed the presence yet."""
        snapshot = self.comms.registry.snapshot()
        if self.agent.fork in snapshot.threads:
            seen = snapshot.status(self.agent.fork).is_running()
        else:
            seen = HeartbeatThreadStatus().when_seen(self.last_written()).is_running()
        return seen or self.tasks_alive()

    def background_tasks(self) -> BackgroundTasks:
        """Every background task its transcript says it started; only lines naming a task are
        decoded."""
        tasks: frozenset[str] = frozenset()
        with self.written() as stream:
            for offset, raw in self.complete_lines(stream, 0, stream.seek(0, 2)):
                if any(name in raw for name in self.NAMES_A_TASK):
                    tasks = self.decode_line(raw, offset).started_task().joined(tasks)
        return BackgroundTasks(tasks)

    NAMES_A_TASK: ClassVar[tuple[bytes, ...]] = (b'"backgroundTaskId"', b'"taskId"')

    def tasks_alive(self) -> bool:
        """Whether one of its background tasks still runs, in its session's tasks."""
        return self.background_tasks().alive(self.session_notices.source.stem)

    async def next_change(self, changes: AsyncIterator[ChangeSignal], signal: ChangeSignal) -> None:
        """The next write to its transcript, its meta or the session's, or, failing one within
        RENEWAL, a wake to judge it again. A write to its transcript, a call it still owes (a
        long one writes nothing), or a background task of its own still running renews its
        fork's presence. Once a subagent waiting on background work of its own has no task
        left running, nothing renews it, and its presence lapses after the silence that lapses
        any heartbeat."""
        wake = asyncio.get_running_loop().call_later(self.RENEWAL, signal.wake)
        try:
            await anext(changes)
        finally:
            wake.cancel()
        at, size = self.renewed
        if time.time() - at >= self.RENEWAL and (
                await asyncio.to_thread(self.written_size) != size or await asyncio.to_thread(self.owes)
                or await asyncio.to_thread(self.tasks_alive)):
            await self.renew()

    async def renew(self) -> None:
        size = await asyncio.to_thread(self.written_size)
        await self.once_available('Subagent presence', partial(
            self.comms.bus.when_open, partial(self.comms.registry.heartbeat, self.agent.fork)))
        self.renewed = (time.time(), size)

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
        with self.written() as stream:
            for offset, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                record = self.decode_line(raw, offset)
                if progress := record.subagent_progress():
                    return () if any(step.owing() for step in progress) else record.answer()
        return ()

    async def deliver_lane(self) -> None:
        """The fork's own messages, from its first one or after its newest attempt; each waits
        for the fork's own Monitor."""
        start = await self.resumed_from(BridgeBeginning(), self.recipient_lookup)
        async with aclosing(self.comms.watch(self.agent.fork, after=start)) as messages:
            async for message in messages:
                await self.accept(message)

    async def run(self) -> None:
        """Start the fork if the subagent works, follow its transcript and deliver its messages
        while it works, then end its watch, record its answer and archive its fork. A fork
        followed only to be retired (its presence lapsed) is not started again."""
        fork = ForkCaller(self.agent.fork)
        if await asyncio.to_thread(self.follows):
            await self.once_available('Subagent start', partial(
                self.comms.bus.when_open, partial(fork.started, self.comms, self.parent, ModelWaitPhase())))
            self.renewed = (time.time(), await asyncio.to_thread(self.written_size))
        async with asyncio.TaskGroup() as tasks:
            lane = tasks.create_task(self.comms.bus.when_open(self.deliver_lane))
            try:
                await self.publish_transcript()
            finally:
                lane.cancel()
                await self.reader.detach()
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
    following: dict[str, FollowedSubagent] = field(default_factory=dict)
    """Each subagent followed now, by its fork's name: its route on the session's bridge."""
    metas: set[Path] = field(default_factory=set)
    """Every meta file this directory has seen written."""

    PATTERN = 'agent-*.meta.json'

    @classmethod
    def of_session(cls, session: LineMonitorBridge, transcript: Path) -> SubagentDirectory:
        return cls(session, SubagentNotices(transcript), transcript.with_suffix('') / 'subagents')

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

    def followers(self, metas: Iterable[Path]) -> Iterator[FollowedSubagent]:
        """A follower for the subagent of each meta."""
        return (FollowedSubagent(self.session, self.session_notices,
                                 meta.with_name(meta.name.removesuffix('.meta.json') + '.jsonl'))
                for meta in metas)

    def subagents(self, metas: Iterable[Path]) -> tuple[FollowedSubagent, ...]:
        """The subagents of these metas that nothing follows now."""
        return tuple(subagent for subagent in self.followers(metas)
                     if subagent.agent.fork not in self.following)

    def resumable_idle(self, agent_type: str) -> tuple[FollowedSubagent, ...]:
        """Every subagent of the session an Agent call for ``agent_type`` should resume instead
        of starting another."""
        since = self.session_notices.context_start()
        return tuple(subagent for subagent in self.followers(self.every_meta())
                     if subagent.resumable_idle(agent_type, since))

    async def followed(self, subagent: FollowedSubagent) -> None:
        try:
            await subagent.run()
        finally:
            del self.following[subagent.agent.fork]

    async def take(self, tasks: asyncio.TaskGroup, metas: Iterable[Path]) -> None:
        """Each subagent that works, or whose fork is still unarchived though the subagent
        stopped while nothing followed it (a bridge restarted, a hook joined it, or its
        presence lapsed while it waited), is followed: its transcript is read up to its end,
        its answer recorded and its fork archived."""
        for subagent in self.subagents(metas):
            if subagent.follows() or await self.comms.bus.when_open(
                    partial(ForkCaller(subagent.agent.fork).unarchived, self.comms)):
                self.following[subagent.agent.fork] = subagent
                tasks.create_task(self.followed(subagent))

    async def follow(self) -> None:
        async with (asyncio.TaskGroup() as tasks,
                    aclosing(Watched.watch_sources(WrittenFilesSource(self.directory))) as changes):
            await anext(changes)
            metas: Iterable[Path] = self.every_meta()
            while True:
                await self.take(tasks, metas)
                metas = self.changed_metas((await anext(changes)).observed)
