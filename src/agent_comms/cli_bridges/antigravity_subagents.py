"""Antigravity background tasks and subagents observed into Core's thread tree.

Antigravity spawns two kinds of child work inside a conversation:
1. Detached background tasks (`run_command`, `schedule`, `run_workflow`) whose start and
   completion/cancellation appear both in ACP tool outputs and in the parent conversation's
   `transcript.jsonl`. Each active task is published as a `HarnessTaskRun` in
   `BackgroundRunStore` so `ThreadBranch.background_runs` (and Toad's `ThreadStrip`) lists
   it live without duplicating Antigravity's own completion notice.
2. Subagents (`invoke_subagent`) that run in their own conversation transcript under
   `~/.gemini/.../brain/<conversationId>/.system_generated/logs/transcript.jsonl`. Each
   active subagent is registered as a `ForkThread` under its parent via `ForkCaller.started`,
   streams its live transcript as that fork's transcript, and archives via
   `ForkCaller.answered` once it finishes or is stopped — matching Claude Code's
   `FollowedSubagent` semantics.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote, urlparse

from agent_comms.cli_bridges.antigravity_protocol import (
    AntigravityRecord,
    AntigravitySession,
    GenericStepRecord,
    PlannerResponseRecord,
    SystemMessageRecord,
)
from agent_comms.cli_bridges.antigravity_transcript import (
    AntigravityJsonLines,
    AntigravityTranscript,
    RecentAntigravityWindow,
    RunningAntigravity,
)
from agent_comms.cli_bridges.claude_protocol import TimedWords
from agent_comms.cli_bridges.claude_subagents import SubagentOutput
from agent_comms.cli_bridges.runtime_updates import FinishedTurn
from agent_comms.comms import Comms
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.transcript_sources import ExternalTranscript
from agent_comms.execution.turn_phase import ModelWaitPhase
from agent_comms.messaging.watched import ChangeSignal, Watched
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.thread_status import HeartbeatThreadStatus
from agent_comms.storage.native_changes import FileSource
from agent_comms.transport.background_runs import (
    BackgroundRunStore,
    ExitedOutcome,
    GoneOutcome,
    HarnessTaskRun,
    KilledOutcome,
    ReturnedOutcome,
    RunOutcome,
)
from agent_comms.transport.tool_caller import ForkCaller


class AntigravitySubagentId(str):
    """Antigravity's conversation UUID for one subagent; Core tracks it as a teammate fork."""

    @property
    def fork(self) -> str:
        compact = re.sub(r"[^a-z0-9]", "", self.lower())
        return f"agy-{compact[:12]}"


def harness_run_id(task_id: str) -> str:
    """Stable, filename-safe `BackgroundRunRecord` id for an Antigravity background task."""
    normalized = re.sub(r"[^A-Za-z0-9._-]+", "-", task_id.strip()).strip("-")
    if len(normalized) > 64:
        parts = [part for part in task_id.split("/") if part]
        if len(parts) >= 2:
            head = re.sub(r"[^A-Za-z0-9]+", "", parts[0])[:8]
            tail = re.sub(r"[^A-Za-z0-9._-]+", "-", parts[-1]).strip("-")
            normalized = f"{head}-{tail}"
        else:
            normalized = normalized[:64]
    return f"agy-{normalized}"


def _uri_to_path(uri: str) -> Path | None:
    stripped = uri.strip()
    if not stripped:
        return None
    if stripped.startswith("file://"):
        parsed = urlparse(stripped)
        if parsed.path:
            return Path(unquote(parsed.path))
        return None
    return Path(stripped)


_BG_START_RE = re.compile(
    r"Tool is running as a background task with task id:\s*(\S+)",
    re.IGNORECASE,
)
_BG_LOG_RE = re.compile(
    r"Task logs are available at:\s*(\S+)",
    re.IGNORECASE,
)
_BG_DESC_RE = re.compile(r"^Task Description:\s*(.+)$", re.MULTILINE)
_BG_FINISHED_RE = re.compile(
    r'Task id\s+"([^"]+)"\s+finished with result:',
    re.IGNORECASE,
)
_BG_CANCELED_RE = re.compile(
    r'Task id\s+"([^"]+)"\s+was canceled',
    re.IGNORECASE,
)
_BG_KILL_OUTPUT_RE = re.compile(
    r'Task\s+"([^"]+)"\s+cancelled\.',
    re.IGNORECASE,
)
_EXIT_CODE_RE = re.compile(r"Command exited with code\s+(-?\d+)")
_SUBAGENT_CREATED_MARKER = "Created the following subagent:"
_MESSAGE_SENDER_RE = re.compile(r"\[Message\][^\n]*\bsender=([0-9a-fA-F-]{8,})")
_BULK_STOP_MARKER = "All your subagents and background tasks have been stopped"


@dataclass(frozen=True)
class ObservedBackgroundTaskStart:
    """One detached Antigravity background task observed at launch."""

    task_id: str
    log: Path
    description: str

    @property
    def run_id(self) -> str:
        return harness_run_id(self.task_id)


@dataclass(frozen=True)
class ObservedBackgroundTaskEnd:
    """Completion or cancellation of a previously launched Antigravity background task."""

    task_id: str
    outcome: RunOutcome

    @property
    def run_id(self) -> str:
        return harness_run_id(self.task_id)


@dataclass(frozen=True)
class ObservedSubagentStart:
    """One Antigravity subagent spawned via `invoke_subagent`."""

    subagent_id: AntigravitySubagentId
    transcript: Path


def parse_background_task_start(
    text: str,
    *,
    default_description: str = "",
    brain_root: Path | None = None,
) -> ObservedBackgroundTaskStart | None:
    match = _BG_START_RE.search(text)
    if match is None:
        return None
    task_id = match.group(1).rstrip(".,;:)")
    log_match = _BG_LOG_RE.search(text)
    log_path = _uri_to_path(log_match.group(1)) if log_match else None
    if log_path is None:
        slug = task_id.rsplit("/", 1)[-1]
        if brain_root is not None:
            conv = task_id.split("/", 1)[0] if "/" in task_id else ""
            base = brain_root / conv if conv else brain_root
            log_path = base / ".system_generated" / "tasks" / f"{slug}.log"
        else:
            log_path = Path(f"{slug}.log")
    desc_match = _BG_DESC_RE.search(text)
    description = (desc_match.group(1).strip() if desc_match else "") or default_description.strip()
    if len(description) > 120:
        description = description[:117] + "..."
    return ObservedBackgroundTaskStart(
        task_id=task_id,
        log=log_path,
        description=description or task_id.rsplit("/", 1)[-1],
    )


def parse_background_task_end(text: str, *, at: float | None = None) -> ObservedBackgroundTaskEnd | None:
    now = time.time() if at is None else at
    finished = _BG_FINISHED_RE.search(text)
    if finished is not None:
        task_id = finished.group(1)
        code_match = _EXIT_CODE_RE.search(text)
        outcome: RunOutcome = (
            ExitedOutcome(now, int(code_match.group(1)))
            if code_match is not None
            else ReturnedOutcome(now)
        )
        return ObservedBackgroundTaskEnd(task_id=task_id, outcome=outcome)
    canceled = _BG_CANCELED_RE.search(text) or _BG_KILL_OUTPUT_RE.search(text)
    if canceled is not None:
        return ObservedBackgroundTaskEnd(task_id=canceled.group(1), outcome=KilledOutcome(now))
    return None


def parse_subagent_start(
    text: str,
    *,
    brain_root: Path | None = None,
) -> ObservedSubagentStart | None:
    marker_pos = text.find(_SUBAGENT_CREATED_MARKER)
    if marker_pos < 0:
        return None
    brace_start = text.find("{", marker_pos)
    if brace_start < 0:
        return None
    decoder = json.JSONDecoder()
    try:
        payload, _end = decoder.raw_decode(text, brace_start)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    conversation_id = str(payload.get("conversationId", "")).strip()
    if not conversation_id:
        return None
    log_uri = str(payload.get("logAbsoluteUri", "")).strip()
    transcript = _uri_to_path(log_uri) if log_uri else None
    if transcript is None and brain_root is not None:
        transcript = brain_root / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
    if transcript is None:
        return None
    return ObservedSubagentStart(
        subagent_id=AntigravitySubagentId(conversation_id),
        transcript=transcript,
    )


def parse_subagent_reply_sender(text: str) -> AntigravitySubagentId | None:
    match = _MESSAGE_SENDER_RE.search(text)
    if match is None:
        return None
    sender = match.group(1).strip()
    if "/" in sender or sender == "system":
        return None
    return AntigravitySubagentId(sender)


def is_bulk_stop_notice(text: str) -> bool:
    return _BULK_STOP_MARKER in text


def resolve_parent_transcript(
    conversation_id: str,
    *,
    home: Path | None = None,
) -> Path | None:
    """Locate the parent conversation's `transcript.jsonl`, even before the first write."""
    try:
        return RunningAntigravity(conversation_id, home=home).source
    except ValueError:
        pass
    base = home or Path.home()
    return (
        base
        / ".gemini"
        / "antigravity-cli"
        / "brain"
        / conversation_id
        / ".system_generated"
        / "logs"
        / "transcript.jsonl"
    )


def _brain_root_for(transcript: Path) -> Path | None:
    parts = transcript.parts
    if ".system_generated" in parts:
        idx = parts.index(".system_generated")
        if idx >= 2:
            return Path(*parts[: idx - 1])
    return None


@dataclass
class FollowedAntigravitySubagent(AntigravityJsonLines):
    """Follow one Antigravity subagent's `transcript.jsonl` as a `ForkThread` under `parent`."""

    comms: Comms
    parent: str
    subagent_id: AntigravitySubagentId
    source: Path
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    renewed: tuple[float, int] = (-1.0, -1)

    RENEWAL: ClassVar[float] = HeartbeatThreadStatus.max_age / 2

    def transcript_path(self) -> Path:
        return AntigravityTranscript.full_source(self.source)

    def _read_lines(self, path: Path, start: int) -> tuple[int, list[AntigravityRecord]]:
        if not path.is_file():
            return start, []
        records: list[AntigravityRecord] = []
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            if end <= start:
                return start, records
            for offset, raw in self.complete_lines(stream, start, end):
                with suppress(ValueError, KeyError):
                    records.append(self.decode_line(raw, offset))
            return stream.tell(), records

    def is_finished_on_disk(self) -> bool:
        """True if the subagent's transcript already ends on a completed reply with no open tools."""
        path = self.transcript_path()
        if not path.is_file():
            return False
        with path.open("rb") as stream:
            for offset, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                with suppress(ValueError, KeyError):
                    record = self.decode_line(raw, offset)
                    if isinstance(record, PlannerResponseRecord):
                        return record.status == "DONE" and not record.tool_calls
                    if isinstance(record, (GenericStepRecord, SystemMessageRecord)):
                        return False
        return False

    def _final_answer(self) -> TimedWords | None:
        path = self.transcript_path()
        if not path.is_file():
            return None
        with path.open("rb") as stream:
            for offset, raw in self.reverse_lines(stream, stream.seek(0, 2)):
                with suppress(ValueError, KeyError):
                    record = self.decode_line(raw, offset)
                    if isinstance(record, PlannerResponseRecord):
                        if not record.tool_calls and record.content.strip():
                            return TimedWords(record.content.strip(), record.timestamp or time.time())
                        return None
        return None

    async def _renew_if_due(self, size: int) -> None:
        now = time.time()
        last_at, last_size = self.renewed
        if now - last_at >= self.RENEWAL or size != last_size:
            await self.comms.bus.when_open(
                partial(self.comms.registry.heartbeat, self.subagent_id.fork)
            )
            self.renewed = (now, size)

    def signal_stopped(self) -> None:
        self.stop_event.set()

    async def run(self) -> None:
        fork = ForkCaller(self.subagent_id.fork)
        if await asyncio.to_thread(self.is_finished_on_disk):
            if await self.comms.bus.when_open(partial(fork.unarchived, self.comms)):
                await self.comms.bus.when_open(partial(fork.answered, self.comms))
            return

        await self.comms.bus.when_open(
            partial(fork.started, self.comms, self.parent, ModelWaitPhase())
        )
        fork_incarnation = await self.comms.bus.when_open(
            lambda: self.comms.registry.require(self.subagent_id.fork).incarnation
        )
        self.renewed = (time.time(), 0)
        session = self.start_state()
        output = SubagentOutput.for_comms(
            ExternalTranscript(Path(self.comms.root), fork_incarnation),
            self.comms,
        )
        cursor = 0
        finished = False

        try:
            async with aclosing(
                Watched.watch_sources(
                    FileSource(self.source),
                    FileSource(self.source.with_name(AntigravityTranscript.FULL_FILENAME)),
                )
            ) as changes:
                signal: ChangeSignal | None = None
                while not self.stop_event.is_set() and not finished:
                    path = self.transcript_path()
                    cursor, records = await asyncio.to_thread(self._read_lines, path, cursor)
                    for record in records:
                        for update in self.record_updates(record, session, record.position, b""):
                            await self.comms.bus.when_open(partial(update.publish, output))
                            if isinstance(update, FinishedTurn):
                                finished = True
                    for update in session.phase.window_ended(session):
                        await self.comms.bus.when_open(partial(update.publish, output))
                    if finished or self.stop_event.is_set():
                        break
                    await self._renew_if_due(cursor)

                    next_change = asyncio.create_task(anext(changes))
                    stop_wait = asyncio.create_task(self.stop_event.wait())
                    done, pending = await asyncio.wait(
                        {next_change, stop_wait},
                        timeout=self.RENEWAL,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task
                    if next_change in done and not next_change.cancelled():
                        with suppress(StopAsyncIteration):
                            signal = next_change.result()
                            del signal
        finally:
            answer = await asyncio.to_thread(self._final_answer)
            if answer is not None:
                await self.comms.bus.when_open(partial(output.record_answer, answer))
            await self.comms.bus.when_open(partial(fork.answered, self.comms))


@dataclass
class AntigravityActivityObserver(RecentAntigravityWindow):
    """Watches one parent Antigravity conversation for detached background tasks and subagents.

    Shared by both `AntigravityAcpBackend` (managed ACP threads, fed live tool outputs and
    kept alive across turns) and `AntigravityBridge` (external CLI sessions).
    """

    comms: Comms
    parent_thread: str
    incarnation: ThreadIncarnation
    parent_transcript: Path
    host_process: ProcessIdentity
    _active_tasks: dict[str, str] = field(default_factory=dict)
    """Antigravity task_id -> `BackgroundRunRecord` run_id currently active."""
    _subagents: dict[str, FollowedAntigravitySubagent] = field(default_factory=dict)
    _subagent_tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    _watch_task: asyncio.Task[None] | None = None
    _closed: bool = False

    @property
    def brain_root(self) -> Path | None:
        return _brain_root_for(self.parent_transcript)

    def ensure_running(self) -> None:
        """Start the background parent-transcript watcher if not already running."""
        if self._closed:
            return
        if self._watch_task is None or self._watch_task.done():
            self._watch_task = asyncio.create_task(self._watch_parent_transcript())

    def observe_tool_output(self, tool_name: str, description: str, output: str) -> None:
        """Observe one live tool output immediately (e.g. from ACP `tool_call_update`)."""
        del tool_name
        if self._closed or not output:
            return
        self._apply_text(output, default_description=description, at=time.time())

    def _start_background_task(self, started: ObservedBackgroundTaskStart, at: float) -> None:
        if started.task_id in self._active_tasks:
            return
        run = HarnessTaskRun(
            run_id=started.run_id,
            thread=self.incarnation,
            log=started.log,
            process=self.host_process,
            started_at=at,
            task_id=started.task_id,
            description=started.description,
        )
        self._active_tasks[started.task_id] = run.run_id
        BackgroundRunStore.of(self.comms).observe_running(run)

    def _finish_background_task(self, ended: ObservedBackgroundTaskEnd) -> None:
        run_id = self._active_tasks.pop(ended.task_id, ended.run_id)
        BackgroundRunStore.of(self.comms).finish_observed(run_id, ended.outcome)

    def _finish_all_active(self, outcome: RunOutcome) -> None:
        store = BackgroundRunStore.of(self.comms)
        for task_id, run_id in tuple(self._active_tasks.items()):
            self._active_tasks.pop(task_id, None)
            store.finish_observed(run_id, outcome)
        for follower in tuple(self._subagents.values()):
            follower.signal_stopped()

    def _start_subagent(self, started: ObservedSubagentStart) -> None:
        key = str(started.subagent_id)
        existing = self._subagent_tasks.get(key)
        if existing is not None and not existing.done():
            return
        follower = FollowedAntigravitySubagent(
            comms=self.comms,
            parent=self.parent_thread,
            subagent_id=started.subagent_id,
            source=started.transcript,
        )
        self._subagents[key] = follower
        task = asyncio.create_task(self._run_subagent(key, follower))
        self._subagent_tasks[key] = task

    async def _run_subagent(self, key: str, follower: FollowedAntigravitySubagent) -> None:
        try:
            await follower.run()
        finally:
            if self._subagents.get(key) is follower:
                self._subagents.pop(key, None)
            task = self._subagent_tasks.get(key)
            if task is asyncio.current_task():
                self._subagent_tasks.pop(key, None)

    def _apply_text(self, text: str, *, default_description: str, at: float) -> None:
        if is_bulk_stop_notice(text):
            self._finish_all_active(KilledOutcome(at))
            return
        if started_task := parse_background_task_start(
            text,
            default_description=default_description,
            brain_root=self.brain_root,
        ):
            self._start_background_task(started_task, at)
            return
        if ended_task := parse_background_task_end(text, at=at):
            self._finish_background_task(ended_task)
            return
        if started_subagent := parse_subagent_start(text, brain_root=self.brain_root):
            self._start_subagent(started_subagent)
            return
        if sender := parse_subagent_reply_sender(text):
            if follower := self._subagents.get(str(sender)):
                follower.signal_stopped()

    def _scan_parent_lines(
        self, path: Path, start: int
    ) -> tuple[int, list[tuple[AntigravityRecord, str]]]:
        """Read complete parent transcript lines from `start` (or recent window when `start < 0`)."""
        if not path.is_file():
            return start, []
        collected: list[tuple[AntigravityRecord, str]] = []
        with path.open("rb") as stream:
            end = stream.seek(0, 2)
            offset_start = self.history_start(stream, end) if start < 0 else start
            if end <= offset_start:
                return offset_start, collected
            for offset, raw in self.complete_lines(stream, offset_start, end):
                with suppress(ValueError, KeyError):
                    record = self.decode_line(raw, offset)
                    if isinstance(record, (GenericStepRecord, SystemMessageRecord)):
                        collected.append((record, record.content))
            return stream.tell(), collected

    def _reconcile_initial(self, records: list[tuple[AntigravityRecord, str]]) -> None:
        """Replay the recent parent window so only STILL-OPEN tasks and subagents are started."""
        open_tasks: dict[str, tuple[ObservedBackgroundTaskStart, float]] = {}
        open_subagents: dict[str, ObservedSubagentStart] = {}
        for record, text in records:
            at = record.timestamp or time.time()
            if is_bulk_stop_notice(text):
                open_tasks.clear()
                open_subagents.clear()
                continue
            if started_task := parse_background_task_start(text, brain_root=self.brain_root):
                open_tasks[started_task.task_id] = (started_task, at)
                continue
            if ended_task := parse_background_task_end(text, at=at):
                open_tasks.pop(ended_task.task_id, None)
                continue
            if started_subagent := parse_subagent_start(text, brain_root=self.brain_root):
                open_subagents[str(started_subagent.subagent_id)] = started_subagent
                continue
            if sender := parse_subagent_reply_sender(text):
                open_subagents.pop(str(sender), None)

        for started_task, at in open_tasks.values():
            self._start_background_task(started_task, at)
        for started_subagent in open_subagents.values():
            self._start_subagent(started_subagent)

    async def follow(self) -> None:
        """Continuously watch the parent transcript until cancelled or closed."""
        await self._watch_parent_transcript()

    async def _watch_parent_transcript(self) -> None:
        cursor = -1
        initial_done = False
        async with aclosing(
            Watched.watch_sources(
                FileSource(self.parent_transcript),
                FileSource(self.parent_transcript.with_name(AntigravityTranscript.FULL_FILENAME)),
            )
        ) as changes:
            while not self._closed:
                path = AntigravityTranscript.full_source(self.parent_transcript)
                cursor, records = await asyncio.to_thread(self._scan_parent_lines, path, cursor)
                if not initial_done:
                    initial_done = True
                    self._reconcile_initial(records)
                else:
                    for record, text in records:
                        at = record.timestamp or time.time()
                        self._apply_text(text, default_description="", at=at)
                try:
                    await anext(changes)
                except StopAsyncIteration:
                    break

    async def close(self) -> None:
        """Stop watching and settle any still-running background tasks & subagents."""
        self._closed = True
        if self._watch_task is not None and not self._watch_task.done():
            self._watch_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._watch_task
        self._watch_task = None
        self._finish_all_active(GoneOutcome(time.time()))
        for task in tuple(self._subagent_tasks.values()):
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self._subagent_tasks.clear()
        self._subagents.clear()
