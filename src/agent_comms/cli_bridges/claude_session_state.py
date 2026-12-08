"""Claude transcript session state, assistant blocks, and started background tasks."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from pydantic import Field, JsonValue, TypeAdapter

from agent_comms.cli_bridges.cli_protocol import Declared, TaggedWire, TextWire, TimestampedWire
from agent_comms.cli_bridges.runtime_updates import (
    ActiveItem,
    CatchUpReadingPhase,
    FinishedItem,
    LiveReadingPhase,
    OfferedToolsObserved,
    ReadingPhase,
    RuntimeInfoObserved,
    RuntimeUpdate,
    SessionFacts,
    StartedItem,
    StatusUpdate,
    ToolDraft,
    TurnEnded,
)
from agent_comms.cli_bridges.session_ledger import SessionLedger
from agent_comms.cli_bridges.shared import FailedReadObserved, ObservedMonitor, ReadResultObserved
from agent_comms.cli_bridges.tool_calls import CliToolArguments, ToolCall
from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.execution.host_platform import HostPlatform
from agent_comms.execution.runtime_observations import TranscriptModelUsage
from agent_comms.execution.turn_item import (
    NamedSourceTurn,
    NativeItemId,
    NativeTurnId,
    NoSourceTurn,
    SourceTurn,
)
from agent_comms.execution.turn_phase import ModelWaitPhase, ToolRunningPhase, TurnPhase
from agent_comms.installer.harness_install import ClaudeCodeHarness
from agent_comms.nominal.field_codec import ToolCallId, TranscriptRecordId
from agent_comms.pi_counts import PiCount, PiCountWire
from agent_comms.registry.thread_identity import OfferedTools, UnobservedTools
from agent_comms.registry.thread_model import ThreadModel
from agent_comms.storage.recorded_time import EventTime
from agent_comms.transcript.transcript_events import (
    AssistantTranscript,
    NarrationTranscript,
    ThinkingTranscript,
    TranscriptEvent,
)
from agent_comms.transport.tool_declaration import one_line


class ClaudeReaderPhase(ReadingPhase):
    """The initial bounded window and live tail have different guarantees."""

    @abstractmethod
    def window_ended(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]: ...

    @abstractmethod
    def missing_tool(self, turn: ClaudeTurn, tool_id: str) -> tuple[RuntimeUpdate, ...]: ...

    @abstractmethod
    def unturned_finish(self) -> tuple[RuntimeUpdate, ...]: ...


@dataclass
class CatchUp(CatchUpReadingPhase, ClaudeReaderPhase):
    pending: tuple[StatusUpdate, ...] = ()
    latest_tools: tuple[OfferedToolsObserved, ...] = ()
    latest_info: tuple[RuntimeInfoObserved, ...] = ()

    def offered(self, update: OfferedToolsObserved) -> tuple[RuntimeUpdate, ...]:
        self.latest_tools = (update,)
        return ()

    def window_ended(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        session.phase = Live()
        return (*self.latest_tools, *self.latest_info, *self.pending)

    def missing_tool(self, turn: ClaudeTurn, tool_id: str) -> tuple[RuntimeUpdate, ...]:
        del turn, tool_id
        return ()

    def unturned_finish(self) -> tuple[RuntimeUpdate, ...]:
        return ()


class Live(LiveReadingPhase, ClaudeReaderPhase):
    def window_ended(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return ()

    def missing_tool(self, turn: ClaudeTurn, tool_id: str) -> tuple[RuntimeUpdate, ...]:
        """A long-running background tool started before the bounded catch-up window (or an
        already-settled tool) may deliver a live result without a local start draft; keep the
        transcript stream alive instead of dropping the session off the bus."""
        return turn.untracked_tool_result(tool_id)

    def unturned_finish(self) -> tuple[RuntimeUpdate, ...]:
        raise ValueError('Claude completed an item before identifying its turn')


@dataclass
class ClaudeToolDraft(ToolDraft):
    """One decoded tool start, preserved until its separately timed result arrives."""

    call: ToolCall

    def completed(
        self, record: TimedRecord, text: str, ok: bool,
    ) -> tuple[TranscriptEvent, ...]:
        return (*self.events, self.call.ended(text, ok, record.position, record.timestamp))

    def read_results_for(
        self,
        observed_record: ObservedMonitor,
        text: str,
        ok: bool,
        reading: frozenset[str],
        source_turn: SourceTurn,
    ) -> tuple[RuntimeUpdate, ...]:
        """What a Read showed the model, beside the paths other Reads in this session still
        have open. A failed Read showed no file but ends its call."""
        observed = ReadResultObserved if ok else FailedReadObserved
        return tuple(
            observed(
                path,
                text,
                observed_record,
                reading,
                source_turn=source_turn,
                layout=self.call.context_rows,
            )
            for path in self.call.context_read_paths()
        )

    def read_results(self, record: TimedRecord, text: str, ok: bool,
                     reading: frozenset[str], source_turn: SourceTurn) -> tuple[RuntimeUpdate, ...]:
        """What a Read showed the model, timed by its own result record, beside the paths other
        Reads in this session still have open. A failed Read showed no file but ends its call."""
        return self.read_results_for(
            ObservedMonitor(record.uuid, record.timestamp), text, ok, reading, source_turn
        )


class ClaudeTurn(ABC):
    """The transcript's identified turn owns item identities."""

    def opened(self, record: TimedRecord) -> ClaudeTurn:
        """Further prompt records belong to the turn already running."""
        return self

    @property
    def source(self) -> SourceTurn:
        return NoSourceTurn()

    @abstractmethod
    def started(self, tool: ClaudeToolDraft,
                phase: ClaudeReaderPhase) -> tuple[RuntimeUpdate, ...]: ...

    @abstractmethod
    def finished(self, item: str, events: tuple[TranscriptEvent, ...],
                 phase: ClaudeReaderPhase) -> tuple[RuntimeUpdate, ...]: ...

    @abstractmethod
    def active(self, tool_id: str, phase: ClaudeReaderPhase,
               turn_phase: TurnPhase) -> tuple[RuntimeUpdate, ...]: ...

    def untracked_tool_result(self, tool_id: str) -> tuple[RuntimeUpdate, ...]:
        """What a live tool result without a local start draft contributes to activity."""
        del tool_id
        return ()


class UnknownTurn(ClaudeTurn):
    def opened(self, record: TimedRecord) -> ClaudeTurn:
        return KnownTurn(NativeTurnId(record.uuid))

    def started(self, tool: ClaudeToolDraft,
                phase: ClaudeReaderPhase) -> tuple[RuntimeUpdate, ...]:
        return phase.unturned_finish()

    def finished(self, item: str, events: tuple[TranscriptEvent, ...],
                 phase: ClaudeReaderPhase) -> tuple[RuntimeUpdate, ...]:
        return phase.unturned_finish()

    def active(self, tool_id: str, phase: ClaudeReaderPhase,
               turn_phase: TurnPhase) -> tuple[RuntimeUpdate, ...]:
        return phase.unturned_finish()


@dataclass(frozen=True)
class KnownTurn(ClaudeTurn):
    id: NativeTurnId

    @property
    def source(self) -> SourceTurn:
        return NamedSourceTurn(self.id)

    def started(self, tool: ClaudeToolDraft,
                phase: ClaudeReaderPhase) -> tuple[RuntimeUpdate, ...]:
        return (StartedItem(self.id, NativeItemId(tool.call.id),
                            ToolRunningPhase(tools=((tool.call.id, tool.call.title),)), tool),)

    def finished(self, item: str, events: tuple[TranscriptEvent, ...],
                 phase: ClaudeReaderPhase) -> tuple[RuntimeUpdate, ...]:
        return (FinishedItem(turn_id=self.id, item_id=NativeItemId(item), events=events),)

    def active(self, tool_id: str, phase: ClaudeReaderPhase,
               turn_phase: TurnPhase) -> tuple[RuntimeUpdate, ...]:
        return (ActiveItem(self.id, NativeItemId(tool_id), turn_phase),)

    def untracked_tool_result(self, tool_id: str) -> tuple[RuntimeUpdate, ...]:
        return (ActiveItem(self.id, NativeItemId(tool_id), ModelWaitPhase()),)


class ReportedVersion(ABC):
    """An optional Claude protocol version reported by the peer."""

    @abstractmethod
    def version_reported(self, owner: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        ...

    @classmethod
    def from_optional(cls, value: str | None) -> ReportedVersion:
        return AbsentReportedVersion() if value is None else HeldReportedVersion(value)


@dataclass(frozen=True)
class AbsentReportedVersion(ReportedVersion):
    """Absent `ReportedVersion` carrying no value."""

    def version_reported(self, owner: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return ()


@dataclass(frozen=True)
class HeldReportedVersion(ReportedVersion):
    """Held `ReportedVersion` carrying its present value."""

    value: str

    def version_reported(self, owner: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return tuple((update for offered in owner.offered_tools.on_version(self.value) for update in owner.offered(offered)))


@dataclass
class ClaudeSession:
    turn: ClaudeTurn = field(default_factory=UnknownTurn)
    tools: dict[str, ClaudeToolDraft] = field(default_factory=dict)
    phase: ClaudeReaderPhase = field(default_factory=CatchUp)
    project: str = ''
    offered_tools: OfferedTools = field(default_factory=UnobservedTools)
    answered_by: TranscriptModelUsage = field(default_factory=TranscriptModelUsage)

    def version_reported(self, version: ReportedVersion) -> tuple[RuntimeUpdate, ...]:
        return version.version_reported(self)

    def offered(self, offered: OfferedTools) -> tuple[RuntimeUpdate, ...]:
        self.offered_tools = offered
        return (OfferedToolsObserved(offered),)

    def answered(self, message: AssistantMessage) -> RuntimeUpdate | None:
        """A model call reports its model and usage once; Claude repeats them on every block."""
        for used in message.usage.context_used.present():
            observation = TranscriptModelUsage(
                model=ThreadModel.reported_by(ClaudeCodeHarness, message.model), context_used=used)
            if observation != self.answered_by:
                self.answered_by = observation
                return RuntimeInfoObserved(observation)
        return None

    def located(self, cwd: str) -> RuntimeUpdate | None:
        if not cwd or cwd == self.project:
            return None
        self.project = cwd
        return SessionFacts(project=cwd)

    def started(self, tool: ClaudeToolDraft) -> tuple[RuntimeUpdate, ...]:
        self.tools[tool.call.id] = tool
        return self.turn.started(tool, self.phase)

    def tool_result(
        self, tool_id: str, text: str, ok: bool, record: TimedRecord,
    ) -> tuple[RuntimeUpdate, ...]:
        try:
            tool = self.tools.pop(tool_id)
        except KeyError:
            return self.phase.missing_tool(self.turn, tool_id)
        return (*self.finished(tool_id, tool.completed(record, text, ok)),
                *self.turn.active(tool_id, self.phase, ModelWaitPhase()),
                *tool.read_results(record, text, ok, frozenset(
                    path for other in self.tools.values()
                    for path in other.call.context_read_paths()), self.turn.source))

    def open_turn(self, record: TimedRecord) -> None:
        self.turn = self.turn.opened(record)

    def finished(self, item: str, events: tuple[TranscriptEvent, ...]) -> tuple[RuntimeUpdate, ...]:
        return self.turn.finished(item, events, self.phase)

    def retired(self, ending: TurnEnded) -> tuple[RuntimeUpdate, ...]:
        self.turn = UnknownTurn()
        return (ending,)


@dataclass(frozen=True)
class TimedWords:
    """Words a transcript record holds, at the time the record was written: what the session
    said to its subagent, or the subagent's answer."""

    text: str
    at: float


@dataclass(frozen=True)
class SubagentNotice(ABC):
    """Claude Code's report, in the parent session's transcript, on its background task
    ``task``, at ``at``. A subagent's task is its agent id, the same across every resume; the
    notice's tool call is whichever call last started or resumed it, so it names no agent. The
    agent can be resumed after any notice, so a notice speaks only for the run before it."""

    task: str
    at: float

    @abstractmethod
    def working(self, finished: bool, owes: Callable[[], bool], live: Callable[[], bool]) -> bool:
        """Whether the agent works after this notice, given whether its meta says it finished,
        through ``owes`` its own transcript, and through ``live`` its fork's presence."""


@dataclass(frozen=True)
class BackgroundTasks:
    """The background tasks an agent started, backgrounded commands and Monitors, by task id.
    Claude Code writes each task's output to `<its temporary directory>/<project>/<session>/
    tasks/<id>.output`, and the task's process holds that file open exactly while it runs: a
    finished, killed or stopped task leaves the file and no holder."""

    tasks: frozenset[str]

    def alive(self, session: str) -> bool:
        """Whether a process of this user holds one of these tasks' output files open."""
        outputs = {f'{task}.output' for task in self.tasks}
        return any(path.name in outputs and path.parent.name == 'tasks'
                   and path.parent.parent.name == session
                   for path in (Path(target) for _, target in HostPlatform.current().open_files()))


class StartedTask(WireModel, ABC):
    """Whether a tool's result started a background task that runs on."""

    @abstractmethod
    def joined(self, tasks: frozenset[str]) -> frozenset[str]:
        """``tasks`` with the task this result started, if it started one."""


class BackgroundTaskStarted(StartedTask):
    """A backgrounded command or a Monitor, by its task id."""

    task: str

    def joined(self, tasks: frozenset[str]) -> frozenset[str]:
        return tasks | {self.task}


class SubagentProgress(ABC):
    """Where a Claude subagent stands, read from the newest transcript record that says it."""

    def owing(self) -> tuple[OwedProgress, ...]:
        """An agent that answered, or was interrupted, owes no next call."""
        return ()


@dataclass(frozen=True)
class AnsweredSubagent(SubagentProgress):
    """Its newest deciding record is a final answer or an interruption: it has stopped."""


@dataclass(frozen=True)
class OwedProgress(SubagentProgress):
    """It is mid-turn: its next record is owed since ``at``."""

    at: float

    def owing(self) -> tuple[OwedProgress, ...]:
        return (self,)

    @abstractmethod
    def doing(self, now: float) -> str:
        """What it last did, as the board names it."""


@dataclass(frozen=True)
class CallingSubagent(OwedProgress):
    """Its newest deciding record is a tool call: the call or the model after it is running."""

    call: ToolCall

    def doing(self, now: float) -> str:
        return (f"its last tool call was {(now - self.at) / 60:.0f} min ago:"
                f" {one_line(self.call.title, 200)}")


class BackgroundCommandResult(WireModel):
    background_task_id: str = Field(alias='backgroundTaskId')

    def started_task(self) -> StartedTask:
        return BackgroundTaskStarted(task=self.background_task_id)


class MonitorTaskResult(WireModel):
    timeout_ms: JsonValue = Field(alias='timeoutMs')
    task_id: str = Field(alias='taskId')

    def started_task(self) -> StartedTask:
        return BackgroundTaskStarted(task=self.task_id)


STARTED_TASK_RESULT: TypeAdapter[BackgroundCommandResult | MonitorTaskResult] = TypeAdapter(
    Annotated[BackgroundCommandResult | MonitorTaskResult, Field(union_mode='left_to_right')]
)


class TimedRecord(TimestampedWire):
    position: int = Field(exclude=True)
    uuid: TranscriptRecordId


class AssistantBlock(TaggedWire, affix="", declared_name=None):

    @classmethod
    def undeclared_tag(cls, tag: str) -> str:
        """Claude Code adds content-block tags; an unread one keeps its record readable."""
        return UnreadableBlock.tag()

    def updates(self, record: TimedRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return ()

    def events(self, record: TimedRecord) -> tuple[TranscriptEvent, ...]:
        return ()

    def said(self) -> tuple[str, ...]:
        """The words this block shows the reader; a tool call or hidden reasoning shows none."""
        return ()

    def answered(self) -> tuple[str, ...]:
        """The words this block answers with; only text does."""
        return ()

    def tally(self, ledger: SessionLedger) -> None:
        ledger.said(self.said())

    def subagent_progress(self, record: TimedRecord) -> tuple[SubagentProgress, ...]:
        """Reasoning decides nothing: the text or call it precedes does."""
        return ()


class UnreadableBlock(AssistantBlock, declared_name='__undeclared__'):
    """A content block whose tag this version does not declare.

    Claude Code writes one when the harness replaces a response, and adds new
    tags over time. The block shows the reader nothing and moves no lifecycle,
    so the records around it still reach the bus.
    """


class TextContent(TextWire, WireModel):
    text: str

    def result_text(self) -> str:
        return self.text


class AssistantText(AssistantBlock, TextContent, declared_name='text'):

    def subagent_progress(self, record: TimedRecord) -> tuple[SubagentProgress, ...]:
        """Text with no call after it in its message is the answer."""
        return (AnsweredSubagent(),)

    def said(self) -> tuple[str, ...]:
        return (self.text,)

    def answered(self) -> tuple[str, ...]:
        return (self.text,)

    def events(self, record: TimedRecord) -> tuple[TranscriptEvent, ...]:
        return (AssistantTranscript(self.text, timestamp=record.timestamp, position=record.position),)


class RedactedThinking(AssistantBlock, declared_name='redacted_thinking'):

    def updates(self, record: TimedRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.turn.active(record.uuid, session.phase, ModelWaitPhase())

    def events(self, record: TimedRecord) -> tuple[TranscriptEvent, ...]:
        return (ThinkingTranscript('', timestamp=record.timestamp, position=record.position),)


class NarrationBlock(RedactedThinking, declared_name='thinking'):
    """Claude Code saves its reasoning under this tag with empty text, and the
    narration it shows before a tool call under the same tag with the text
    filled in. The text is a message to the reader, never hidden reasoning."""

    thinking: str

    def said(self) -> tuple[str, ...]:
        """Saved reasoning is empty; narration is what the reader saw."""
        return (self.thinking,) if self.thinking else ()

    def events(self, record: TimedRecord) -> tuple[TranscriptEvent, ...]:
        if not self.thinking:
            return super().events(record)
        return (NarrationTranscript(self.thinking, timestamp=record.timestamp, position=record.position),)


class ToolUse(AssistantBlock, declared_name='tool_use'):
    id: ToolCallId
    name: str
    input: dict[str, JsonValue]

    def tally(self, ledger: SessionLedger) -> None:
        ledger.called(str(self.id), self.name)

    def updates(self, record: TimedRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        call = self.call()
        return session.started(ClaudeToolDraft(
            EventTime.capture(record.timestamp),
            (call.started(record.position, record.timestamp),), call))


    def call(self) -> ToolCall:
        return CliToolArguments.decode(ToolCall(self.id, self.name, self.input), self.input)

    def subagent_progress(self, record: TimedRecord) -> tuple[SubagentProgress, ...]:
        return (CallingSubagent(record.timestamp, self.call()),)


class ClaudeUsage(WireModel):
    """Tokens one model call read; their sum is the context the next call starts from."""

    input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    @property
    def context_used(self) -> PiCount:
        """Claude's local notices carry zero usage: no model call, nothing reported."""
        return PiCountWire.decode(
            self.input_tokens + self.cache_creation_input_tokens + self.cache_read_input_tokens)


class AssistantMessage(WireModel):
    content: list[Declared[AssistantBlock]]
    model: str = ''
    usage: ClaudeUsage = Field(default_factory=ClaudeUsage)
