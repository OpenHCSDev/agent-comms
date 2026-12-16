"""Claude's completed JSONL blocks own transcript items and activity."""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import ClassVar, Literal
from xml.etree import ElementTree

from pydantic import (
    Field,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from agent_comms.cli_bridges.claude_monitor_frames import ClaudeMonitorFrame
from agent_comms.cli_bridges.claude_session_state import (
    STARTED_TASK_RESULT,
    AnsweredSubagent,
    AssistantMessage,
    ClaudeSession,
    OwedProgress,
    StartedTask,
    SubagentNotice,
    SubagentProgress,
    ClaudeTextContent,
    LedgerTallied,
    TimedRecord,
    TimedWords,
)
from agent_comms.cli_bridges.cli_protocol import (
    Declared,
    DeliveryAwareWire,
    HistoryRecord,
    OpenWire,
    RecordUpdateWire,
    StructuredTurnWire,
    SubagentProgressWire,
    TaggedWire,
    TurnEndingWire,
    WireHeader,
)
from agent_comms.cli_bridges.runtime_updates import (
    AllTurnsCancelled,
    HiddenItem,
    HistoryNotice,
    RuntimeUpdate,
    SessionFacts,
    Summarized,
    TurnStarted,
)
from agent_comms.cli_bridges.session_ledger import SessionLedger
from agent_comms.cli_bridges.shared import (
    MonitorFrame,
    MonitorObservation,
    ObservedMonitor,
)
from agent_comms.cli_bridges.wire_models import WireModel
from agent_comms.execution.turn_item import (
    NativeTurnId,
    SourceTurn,
)
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.registry.thread_identity import OfferedTools, ToolName
from agent_comms.registry.thread_text import ThreadText
from agent_comms.transcript.transcript_events import SpokenTextWire, UserTranscript
import logging
from agent_comms.cli_bridges.cli_protocol import (
    BeginsHistory,
)
from agent_comms.cli_bridges.runtime_updates import AllTurnsEnded
from agent_comms.transcript.transcript_events import NoticeTranscript

class SubtypeHeader(WireHeader):
    type: str = Field(alias='subtype')
class SystemEvent(
    TaggedWire, StructuredTurnWire, affix="",
):
    header = SubtypeHeader

    @classmethod
    def undeclared_tag(cls, tag: str) -> str:
        """Claude Code extends this family without telling us, so a subtype this build does
        not declare reads as the unmodelled notice rather than refusing the record."""
        logging.info('Claude Code wrote system subtype %r, which this build does not model', tag)
        return UnmodelledSystemEvent.tag()

    def begins_history(self) -> bool:
        return False
class BridgeStatus(SystemEvent, declared_name='bridge_status'):
    """The remote-control banner and link, not a conversation or turn update."""

    content: str
    url: str
class TurnDuration(SystemEvent, declared_name='turn_duration'):

    def ends_turn(self) -> bool:
        return True

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.retired(AllTurnsEnded())
class CompactBoundary(BeginsHistory, SystemEvent, TimedRecord, declared_name='compact_boundary'):
    """Claude compacts inside a turn or between two, so the boundary opens the turn its notice
    belongs to, exactly as a prompt does; the summary record after it joins that turn."""

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        session.open_turn(self)
        return session.finished(self.uuid, (NoticeTranscript('Context compacted', timestamp=self.timestamp, position=self.position),))

    def compacted_at(self) -> tuple[float, ...]:
        return (self.timestamp,)
class StopHookSummary(SystemEvent, declared_name='stop_hook_summary'):
    """A cloud session writes no turn_duration (0 against 17 of these in claude-remote-d), so this
    is the only end of its turn. A hook with output usually continues the turn: in one local
    session, 73 of 121 such summaries were followed by more of the assistant, and 2 of 109 without
    output were."""

    has_output: bool = Field(default=True, alias='hasOutput')

    def ends_turn(self) -> bool:
        return not self.has_output

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.retired(AllTurnsEnded()) if self.ends_turn() else ()
class Informational(SystemEvent, declared_name='informational'):
    pass
class ScheduledTaskFire(SystemEvent, declared_name='scheduled_task_fire'):
    pass
class LocalCommand(SystemEvent, declared_name='local_command'):
    pass
class AwaySummary(SystemEvent, declared_name='away_summary'):
    pass
class AgentsKilled(SystemEvent, declared_name='agents_killed'):
    pass
class ModelRefusalNoFallback(SystemEvent, declared_name='model_refusal_no_fallback'):
    pass
class ModelRefusalFallback(SystemEvent, declared_name='model_refusal_fallback'):
    """Claude Code's notice that a model's safeguards refused a request and it is retrying on
    the fallback model. It delivers nothing and ends no turn; undeclared, its first record
    stopped claude-laptop's bridge on 2026-11-08, and every restart died on the same line."""
class ApiError(SystemEvent, declared_name='api_error'):
    """Claude Code's notice that it is retrying a failed API request (a 529 overload, say). It
    delivers nothing and ends no turn; undeclared, its first record stopped claude-b-ui's watch
    on 2026-11-06 at 19:53Z."""
class UnmodelledSystemEvent(SystemEvent, declared_name='unmodelled'):
    """A notice from a newer Claude Code than this build models.

    Claude Code owns this vocabulary and adds to it whenever it likes, and twice in two days
    an undeclared subtype took a whole session's delivery down rather than costing one unread
    notice: api_error stopped claude-b-ui's watch on 2026-11-06, and model_refusal_fallback
    stopped this bridge on 2026-11-08 on every single reconnect. A notice nobody acts on must
    not be able to do that, so SystemEvent answers TaggedWire.undeclared_tag with this member.

    It inherits every default: delivers nothing, ends no turn, begins no history. A subtype we
    do want behaviour from is still declared on its own, and until someone declares it this
    one keeps the session alive instead of waiting for a release.
    """



class SubagentStop(SubagentNotice):
    """It stopped: completed, failed, killed or stopped, with nothing of its own running."""

    def working(self, finished: bool, owes: Callable[[], bool], live: Callable[[], bool]) -> bool:
        return False


class SubagentWaiting(SubagentNotice):
    """It ended its turn to wait on background work of its own, and resumes when that work
    reports. Its own transcript owes nothing and Claude Code writes its meta finished, and no
    later notice may come, so it works while its fork's presence is current: the silence that
    lapses any heartbeat ends its wait as well."""

    def working(self, finished: bool, owes: Callable[[], bool], live: Callable[[], bool]) -> bool:
        return live()


class NoTaskStarted(StartedTask):
    """A result that started nothing that runs on."""

    def joined(self, tasks: frozenset[str]) -> frozenset[str]:
        return tasks


@dataclass(frozen=True)
class NoSubagentNotice:
    """No notice on the agent since its own transcript was last written: its meta and its
    transcript decide."""

    at: float = -math.inf

    def working(self, finished: bool, owes: Callable[[], bool], live: Callable[[], bool]) -> bool:
        return not finished and owes()


@dataclass(frozen=True)
class PromptedSubagent(OwedProgress):
    """Its newest deciding record is a prompt: it has made no tool call since."""

    def doing(self, now: float) -> str:
        return f"it was prompted {(now - self.at) / 60:.0f} min ago and has made no tool call since"


class ClaudeRecord(
    TaggedWire,
    DeliveryAwareWire,
    SpokenTextWire,
    StructuredTurnWire,
    HistoryRecord,
    LedgerTallied,
    affix="",
):
    cwd: str = ''
    version: str | None = None

    def opening_position(self, following: int) -> int:
        return following

    def subagent_progress(self) -> tuple[SubagentProgress, ...]:
        """Where this record says its agent stands; metadata and notices say nothing."""
        return ()

    def subagent_notices(self) -> tuple[SubagentNotice, ...]:
        """What this record reports on the session's background agents; only a task
        notification reports anything."""
        return ()

    def started_task(self) -> StartedTask:
        """The background task the call this record answers started; most start none."""
        return NoTaskStarted()

    def parent_inputs(self) -> tuple[TimedWords, ...]:
        """In a subagent's transcript, what the session that started it said to it here: its
        task, or a later message. Most records carry none."""
        return ()

    def answer(self) -> tuple[TimedWords, ...]:
        """What the model answered in this record, without its reasoning or tool calls."""
        return ()

    def version_updates(self, state: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        """Version update emitted by this record when it carries a Claude version."""
        return () if self.version is None else state.version_reported(self.version)


class ImageContent(WireModel):
    def result_text(self) -> str:
        return '[image]'


class ConversationClaudeRecord(ClaudeRecord, declared_name=None):
    """Claude transcript records carrying turn messages that tally and track subagent progress."""

    def tally(self, ledger: SessionLedger) -> None:
        for block in self.message.content:
            block.tally(ledger)

    def subagent_progress(self) -> tuple[SubagentProgress, ...]:
        """Its last deciding block, so text before a call reads as the call."""
        return tuple(progress for block in reversed(self.message.content)
                     for progress in block.subagent_progress(self))


class AssistantRecord(ConversationClaudeRecord, TimedRecord, declared_name='assistant'):
    message: AssistantMessage

    def said(self) -> tuple[str, ...]:
        return tuple(words for block in self.message.content for words in block.said())

    def answer(self) -> tuple[TimedWords, ...]:
        words = tuple(text for block in self.message.content for text in block.answered())
        return (TimedWords('\n\n'.join(words), self.timestamp),) if words else ()

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        """Claude can answer with no prompt record of its own, right after the last turn's
        duration: a queued notification is one way. The assistant record then opens the turn."""
        session.open_turn(self)
        updates = [update for block in self.message.content for update in block.updates(self, session)]
        events = tuple(event for block in self.message.content for event in block.events(self))
        if events:
            updates.extend(session.finished(self.uuid, events))
        if (answered := session.answered(self.message)) is not None:
            updates.append(answered)
        return tuple(updates)


class ResultPart(TaggedWire, affix=""):

    @abstractmethod
    def result_text(self) -> str: ...


class ResultText(ClaudeTextContent, ResultPart, declared_name='text'):
    pass


class ResultImage(ImageContent, ResultPart, declared_name='image'):
    pass


class ResultToolReference(ResultPart, declared_name='tool_reference'):
    tool_name: str

    def result_text(self) -> str:
        return f'Tool available: {self.tool_name}'


class KindHeader(WireHeader):
    type: str = Field(alias='kind')


class PromptOrigin(TaggedWire, affix=""):
    """Who wrote a prompt. Only a person's prompt is shown live as input;
    another agent's message is conversation history the live view hides."""
    header = KindHeader

    def prompt(self, record: TimedRecord, text: str,
               session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return ()

    def absorbed(self, record: TimedRecord, text: str,
                 session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        """The prompt Claude folded into the turn already running."""
        return ()

    def request(self, text: str) -> str:
        return ''

    def owner_words(self, text: str) -> tuple[str, ...]:
        """The words the person typed; only a person's prompt carries any."""
        return ()

    def delivered(self, text: str) -> tuple[MessageReference, ...]:
        """The bus messages this prompt carried; only a watch's task notification carries any."""
        return ()

    def subagent_notices(self, text: str, at: float) -> tuple[SubagentNotice, ...]:
        """What this prompt, written at ``at``, reports on the session's background agents."""
        return ()

    def parent_words(self, text: str) -> tuple[str, ...]:
        """What the session that started a subagent said to it in this prompt."""
        return ()

    def user_record_type(self, header: ClaudeUserHeader) -> type[ClaudeRecord]:
        """The specialized Claude record class for a wire ``user`` envelope with this origin."""
        if 'prompt_id' not in header.model_fields_set:
            return LocalCommandOutput
        if header.is_compact_summary:
            return CompactSummary
        if header.is_meta and not {'origin', 'turn_origin'} & header.model_fields_set:
            return HarnessNote
        return UserRecord


class ParentWritten(PromptOrigin, declared_name=None):
    """A prompt the session that started a subagent wrote to it: its task, or a later message."""

    def parent_words(self, text: str) -> tuple[str, ...]:
        return (text,)


class Prompting(PromptOrigin, declared_name=None):
    """An origin whose text is a request to the model."""

    def request(self, text: str) -> str:
        return text

    def prompt(self, record: TimedRecord, text: str,
               session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (TurnStarted(), *self.absorbed(record, text, session))

    def absorbed(self, record: TimedRecord, text: str,
                 session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (HiddenItem((UserTranscript.at(text, record.position, record.timestamp),)),)


class AgentPrompt(Prompting, declared_name=None):
    """Input another agent wrote: the directing session, or a peer session. It never
    starts a turn of its own."""

    def prompt(self, record: TimedRecord, text: str,
               session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return self.absorbed(record, text, session)


class HumanPrompt(Prompting, declared_name='human'):

    def owner_words(self, text: str) -> tuple[str, ...]:
        return (text,)

    def absorbed(self, record: TimedRecord, text: str,
                 session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.finished(
            record.uuid, (UserTranscript.at(text, record.position, record.timestamp),))


class TaskNotification(PromptOrigin, declared_name='task-notification'):
    """Its specialized user record owns task-envelope decoding; queued into a running
    turn, the envelope arrives as the prompt."""
    kind: Literal['task-notification']

    def absorbed(self, record: TimedRecord, text: str,
                 session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return TaskEnvelope.from_text(text).updates(record, session.turn.source)

    def delivered(self, text: str) -> tuple[MessageReference, ...]:
        return TaskEnvelope.from_text(text).delivered()

    def subagent_notices(self, text: str, at: float) -> tuple[SubagentNotice, ...]:
        return TaskEnvelope.from_text(text).notices(at)

    def user_record_type(self, header: ClaudeUserHeader) -> type[ClaudeRecord]:
        return TaskUserRecord if 'prompt_id' in header.model_fields_set else TaskNoticeRecord


class PeerMessage(AgentPrompt, declared_name='peer'):
    pass


class CoordinatorMessage(ParentWritten, AgentPrompt, declared_name='coordinator'):
    """The session that started this subagent, writing to it while it works."""


class AutoContinuation(PromptOrigin, declared_name='auto-continuation'):
    pass


class ToolSupplied(ParentWritten, Prompting, declared_name=None):
    """Text Claude records without a sender: a subagent's task, or a local command's echo.
    It starts a turn; the live view does not show it as the person's prompt. In a subagent's
    transcript it is the task its session gave it."""


class Originated(WireModel):
    """Who wrote a prompt, whether it opened a user record or was queued into a running turn.
    Its origin answers what the prompt's text means, so each member says only where the text is."""
    origin: Declared[PromptOrigin] = Field(default_factory=ToolSupplied)

    @abstractmethod
    def prompt_text(self) -> str: ...

    def owner_words(self) -> tuple[str, ...]:
        return self.origin.owner_words(self.prompt_text())

    def delivered(self) -> tuple[MessageReference, ...]:
        return self.origin.delivered(self.prompt_text())

    def notices_at(self, at: float) -> tuple[SubagentNotice, ...]:
        return self.origin.subagent_notices(self.prompt_text(), at)

    def parent_words(self) -> tuple[str, ...]:
        """A record holding only tool results says nothing."""
        return self.origin.parent_words(text) if (text := self.prompt_text()) else ()


class UserBlock(TaggedWire, TurnEndingWire, SubagentProgressWire, LedgerTallied, affix=""):

    def updates(self, record: TimedRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (TurnStarted(),)

    def prompt_text(self) -> str:
        return ''


class UserText(UserBlock, ClaudeTextContent, declared_name='text'):

    def prompt_text(self) -> str:
        return self.text

    def ends_turn(self) -> bool:
        return self.text.startswith('[Request interrupted by user')

    def subagent_progress(self, record: TimedRecord) -> tuple[SubagentProgress, ...]:
        """A prompt owes the agent's next call; an interruption ended its turn."""
        return (AnsweredSubagent(),) if self.ends_turn() else (PromptedSubagent(record.timestamp),)

    def updates(self, record: UserRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        if self.ends_turn():
            return session.retired(AllTurnsCancelled())
        return record.origin.prompt(record, self.text, session)


class UserImage(UserBlock, ImageContent, declared_name='image'):
    pass


class ContentBlocks(WireModel):
    """Claude's string shorthand is decoded once for both content families."""

    @field_validator('content', mode='before', check_fields=False)
    @classmethod
    def blocks(cls, value: str | list) -> list:
        return [{'type': 'text', 'text': value}] if isinstance(value, str) else value


class TaskEnvelope(DeliveryAwareWire, WireModel, ABC):
    @classmethod
    def from_text(cls, text: str) -> TaskEnvelope:
        if not text.startswith('<task-notification>'):
            return ForeignTaskNotification(text=text)
        # Claude Code appends sibling blocks (system-reminder) after the envelope in the same record.
        envelope, closing, _ = text.partition('</task-notification>')
        try:
            root = ElementTree.fromstring(envelope + closing)
        except ElementTree.ParseError:
            # A transcript replays its window on every re-arm, so raising here would stop the
            # session's chat and activity for good over one record.
            return ForeignTaskNotification(text=text)
        if root.find('tool-use-id') is not None:
            return AgentTaskNotification.of(root.findtext('task-id', ''), root.findtext('note', ''))
        event = root.find('event')
        if event is None:
            return ForeignTaskNotification(text=text)
        return MonitorTaskNotification(frames=ClaudeMonitorFrame.decode_event(''.join(event.itertext())))

    def updates(self, record: TimedRecord, source_turn: SourceTurn) -> tuple[RuntimeUpdate, ...]:
        """What this notification shows live; only a watch's event shows anything."""
        return ()

    def notices(self, at: float) -> tuple[SubagentNotice, ...]:
        """What this notification, written at ``at``, reports on the session's background agents."""
        return ()


class ForeignTaskNotification(TaskEnvelope):
    text: str


class AgentTaskNotification(TaskEnvelope):
    """Claude Code telling the session that one of its background tasks ended its turn, named
    by its task id. It fires each time; it shows nothing live. Its status is "completed"
    whether the task finished or only waits on work of its own, so its note says which."""

    task: str

    @classmethod
    def of(cls, task: str, note: str) -> AgentTaskNotification:
        """The member the note names; the boundary decides it once."""
        if AgentWaitingNotification.NOTE in note:
            return AgentWaitingNotification(task=task)
        return AgentStoppedNotification(task=task)


class AgentStoppedNotification(AgentTaskNotification):
    """The task stopped with nothing of its own still running."""

    def notices(self, at: float) -> tuple[SubagentNotice, ...]:
        return (SubagentStop(self.task, at),)


class AgentWaitingNotification(AgentTaskNotification):
    """The task ended its turn with background work of its own still running, and resumes
    when that work reports."""

    NOTE: ClassVar[str] = 'stopped with background work of its own still running'
    """What Claude Code's note on such a notification says."""

    def notices(self, at: float) -> tuple[SubagentNotice, ...]:
        return (SubagentWaiting(self.task, at),)


class MonitorTaskNotification(TaskEnvelope):
    frames: tuple[MonitorFrame, ...]

    def delivered(self) -> tuple[MessageReference, ...]:
        return tuple(reference for frame in self.frames for reference in frame.delivered())

    def updates(self, record: TimedRecord, source_turn: SourceTurn) -> tuple[RuntimeUpdate, ...]:
        return tuple(MonitorObservation(frame, ObservedMonitor(record.uuid, record.timestamp),
                                        source_turn=source_turn)
                     for frame in self.frames)


class TaskText(WireModel):
    """External task-record text block owning envelope decoding and observations."""
    type: Literal['text'] = 'text'
    text: TaskEnvelope

    @field_validator('text', mode='before')
    @classmethod
    def envelope(cls, value: str) -> TaskEnvelope:
        return TaskEnvelope.from_text(value)

    def updates(self, record: TimedRecord, source_turn: SourceTurn) -> tuple[RuntimeUpdate, ...]:
        return self.text.updates(record, source_turn)

    def delivered(self) -> tuple[MessageReference, ...]:
        return self.text.delivered()

    def notices(self, at: float) -> tuple[SubagentNotice, ...]:
        return self.text.notices(at)


class TaskMessage(ContentBlocks):
    content: list[TaskText]

    def updates(self, record: TimedRecord, source_turn: SourceTurn) -> tuple[RuntimeUpdate, ...]:
        return tuple(update for block in self.content for update in block.updates(record, source_turn))

    def delivered(self) -> tuple[MessageReference, ...]:
        return tuple(reference for block in self.content for reference in block.delivered())

    def notices(self, at: float) -> tuple[SubagentNotice, ...]:
        return tuple(notice for block in self.content for notice in block.notices(at))


class ToolResult(UserBlock, ContentBlocks, declared_name='tool_result'):
    tool_use_id: ToolCallId
    content: list[Declared[ResultPart]]
    is_error: bool = False

    def tally(self, ledger: SessionLedger) -> None:
        ledger.resulted(str(self.tool_use_id), self.is_error)

    def updates(self, record: TimedRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return session.tool_result(
            self.tool_use_id, '\n'.join(part.result_text() for part in self.content),
            not self.is_error, record)


class UserMessage(ContentBlocks):
    content: list[Declared[UserBlock]]

    def text(self) -> str:
        return '\n'.join(text for block in self.content if (text := block.prompt_text()))


class PromptRecord(ClaudeRecord, TimedRecord, declared_name=None):
    """The first prompt after retirement owns the turn; promptId may be reused."""

    promptId: NativeTurnId

    def opening_position(self, following: int) -> int:
        return self.position

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        session.open_turn(self)
        return self.opened_updates(session)

    @abstractmethod
    def opened_updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]: ...


class ClaudeUserHeader(WireHeader):
    """Claude's sparse user header; Pydantic owns which fields were supplied."""

    prompt_id: str = Field(default='', alias='promptId')
    origin: Declared[PromptOrigin] = Field(default_factory=ToolSupplied)
    is_compact_summary: bool = Field(default=False, alias='isCompactSummary')
    is_meta: bool = Field(default=False, alias='isMeta')
    turn_origin: str = Field(default='', alias='turnOrigin')

    def record_type(self) -> type[ClaudeRecord]:
        return self.origin.user_record_type(self)


class UserEnvelopeRecord(
    ConversationClaudeRecord,
    Originated,
    PromptRecord,
    declared_name=None,
):
    """Shared user-envelope wire shape for normal prompts and Claude compact summaries."""

    message: UserMessage
    tool_use_result: StartedTask = Field(default_factory=NoTaskStarted, alias='toolUseResult')
    """Claude Code's own record of a tool's result, decoded once at the wire boundary."""

    @field_validator('tool_use_result', mode='before')
    @classmethod
    def decode_started_task(cls, value: JsonValue) -> StartedTask:
        """Only two shapes name a task that runs on: a backgrounded command's
        `backgroundTaskId`, or a Monitor's `taskId` beside its `timeoutMs`."""
        try:
            return STARTED_TASK_RESULT.validate_python(value).started_task()
        except ValidationError:
            return NoTaskStarted()

    def started_task(self) -> StartedTask:
        return self.tool_use_result

    def ends_turn(self) -> bool:
        return any(block.ends_turn() for block in self.message.content)

    def subagent_notices(self) -> tuple[SubagentNotice, ...]:
        return self.notices_at(self.timestamp)

    def prompt_text(self) -> str:
        return self.message.text()


class UserRecord(UserEnvelopeRecord, declared_name='user'):
    @classmethod
    def refine_tag(cls, value: Mapping[str, object]) -> str:
        return ClaudeUserHeader.model_validate(value).record_type().tag()

    def parent_inputs(self) -> tuple[TimedWords, ...]:
        return tuple(TimedWords(text, self.timestamp) for text in self.parent_words())

    def opened_updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return tuple(update for block in self.message.content for update in block.updates(self, session))

    def request(self) -> str:
        return self.origin.request(self.message.text())


class CompactSummary(UserEnvelopeRecord, declared_name='compact-summary'):
    """Claude's summary of the conversation before its latest compaction."""

    def opened_updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (TurnStarted(), Summarized(self.message.text()))


class TaskRecord(ClaudeRecord, TimedRecord, declared_name=None):
    """A task notification and its delivery evidence, whether or not it opens a turn."""

    origin: TaskNotification
    message: TaskMessage

    def task_updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return self.message.updates(self, session.turn.source)

    def delivered(self) -> tuple[MessageReference, ...]:
        return self.message.delivered()

    def subagent_notices(self) -> tuple[SubagentNotice, ...]:
        return self.message.notices(self.timestamp)


class TaskNoticeRecord(TaskRecord, declared_name='task-notice'):
    """An asynchronous task notification joins the active turn or opens its own."""

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        session.open_turn(self)
        return self.task_updates(session)


class TaskUserRecord(PromptRecord, TaskRecord, declared_name='task-user'):
    """A task notification whose prompt identity opens its exact source turn."""

    def opened_updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return self.task_updates(session)


class SystemRecord(ClaudeRecord, declared_name='system'):
    subtype: Declared[SystemEvent]

    @model_validator(mode='before')
    @classmethod
    def decode_subtype(cls, value: dict) -> dict:
        # Claude places both discriminators on one envelope. Decode that shape
        # once; its declared subtype owns the behavior and any retained fields.
        return {**value, 'subtype': value}

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return self.subtype.updates(session)

    def begins_history(self) -> bool:
        return self.subtype.begins_history()

    def compacted_at(self) -> tuple[float, ...]:
        return self.subtype.compacted_at()

    def ends_turn(self) -> bool:
        return self.subtype.ends_turn()


class MetadataRecord(ClaudeRecord, declared_name=None):
    pass


class FrameLink(MetadataRecord, declared_name="frame-link"):
    """A harness artifact frame link; no model input, delivery claim or turn boundary."""


class DataFlowRecords(MetadataRecord, declared_name="data-flow-records"):
    """The harness's own record of which tools moved data; no model input or turn boundary."""


class AttachmentPayload(OpenWire, DeliveryAwareWire, RecordUpdateWire, affix=""):

    def owner_words(self) -> tuple[str, ...]:
        """What the person typed in this attachment; only a queued prompt carries any."""
        return ()

    def notices_at(self, at: float) -> tuple[SubagentNotice, ...]:
        """What this attachment reports on background agents; only a queued prompt reports any."""
        return ()

    def parent_words(self) -> tuple[str, ...]:
        """What the session said to its subagent in this attachment; only a queued prompt says any."""
        return ()


class QueuedCommand(Originated, AttachmentPayload, declared_name='queued_command'):
    """A prompt sent while a turn runs: its origin decides what the folded-in text is."""
    prompt: UserMessage

    @field_validator('prompt', mode='before')
    @classmethod
    def message(cls, value: str | list) -> dict:
        # Claude stores the queued prompt as a bare user message content.
        return {'content': value}

    def updates(self, record: TimedRecord, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return self.origin.absorbed(record, self.prompt.text(), session)

    def prompt_text(self) -> str:
        return self.prompt.text()


class ForeignAttachment(AttachmentPayload, declared_name='foreign'):
    """An attachment tag this build does not model."""


class Attachment(ClaudeRecord, TimedRecord, declared_name='attachment'):
    attachment: Declared[AttachmentPayload]

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return self.attachment.updates(self, session)

    def owner_words(self) -> tuple[str, ...]:
        return self.attachment.owner_words()

    def delivered(self) -> tuple[MessageReference, ...]:
        return self.attachment.delivered()

    def subagent_notices(self) -> tuple[SubagentNotice, ...]:
        return self.attachment.notices_at(self.timestamp)

    def parent_inputs(self) -> tuple[TimedWords, ...]:
        return tuple(TimedWords(text, self.timestamp) for text in self.attachment.parent_words())


class QueueOperation(MetadataRecord, declared_name='queue-operation'):
    pass


class Mode(MetadataRecord, declared_name='mode'):
    pass


class PermissionMode(MetadataRecord, declared_name='permission-mode'):
    pass


class AtisLatch(MetadataRecord, declared_name='atis-latch'):
    pass


class DataFlowIncomplete(MetadataRecord, declared_name='data-flow-incomplete'):
    """Claude Code's note that its data-flow records are partial; nothing here reaches the bus."""


class DerivedFrom(MetadataRecord, declared_name='derived-from'):
    """The sessions a resumed or forked transcript continues; nothing here reaches the bus."""


class HistorySuppression(MetadataRecord, declared_name='history-suppression'):
    pass


class LastPrompt(MetadataRecord, declared_name='last-prompt'):
    pass


class AiTitle(MetadataRecord, declared_name='ai-title'):
    pass


class ToolsUsed(MetadataRecord, declared_name='tools-used'):
    """The tools the conversation had used, recorded at a compaction; nothing here reaches the bus."""


class PrLink(MetadataRecord, declared_name='pr-link'):
    pass


class Relocated(MetadataRecord, declared_name='relocated'):
    """The session moved to another working directory, as entering a worktree does."""


class WorktreeState(MetadataRecord, declared_name='worktree-state'):
    """The worktree the session entered; nothing here reaches the bus."""


class FileHistorySnapshot(MetadataRecord, declared_name='file-history-snapshot'):
    pass


class FileHistoryDelta(MetadataRecord, declared_name='file-history-delta'):
    pass


class CostState(MetadataRecord, declared_name='cost-state'):
    pass


class ApiRequest(MetadataRecord, declared_name='api-request'):
    """The parameters of one model request the harness sent."""


class OfferedClaudeTool(WireModel):
    name: str


class ClaudeRequestShape(WireModel):
    tools: list[OfferedClaudeTool] | None = None

    def offered(self, previous: OfferedTools) -> tuple[OfferedTools, ...]:
        if self.tools is None:
            return previous.without_catalogue()
        return previous.on_catalogue(frozenset(ToolName(tool.name) for tool in self.tools))


class ApiRequestShape(MetadataRecord, declared_name='api-request-shape'):
    """The system prompt and tools a request was sent with, stored once by hash."""

    shape: ClaudeRequestShape
    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return tuple(update for offered in self.shape.offered(session.offered_tools)
                     for update in session.offered(offered))


class ApiRequestBlob(MetadataRecord, declared_name='api-request-blob'):
    """One message a request carried, stored once by hash."""


class ApiRequestResumed(MetadataRecord, declared_name='api-request-resumed'):
    """A resumed request record written by Claude Code 2.1.333+."""


class ApiRequestRoute(MetadataRecord, declared_name='api-request-route'):
    """The model routing record written by cloud Claude Code sessions."""


class AgentSetting(MetadataRecord, declared_name='agent-setting'):
    """The agent setting recorded on the session."""


class AgentColor(MetadataRecord, declared_name='agent-color'):
    """The agent display color recorded on the session."""


class IsolationLatch(MetadataRecord, declared_name='isolation-latch'):
    """The isolation latch state recorded on the session."""


class DevMods(MetadataRecord, declared_name='dev-mods'):
    """Developer modification folder metadata recorded on the session."""


class MemoryMode(MetadataRecord, declared_name='memory-mode'):
    """The session memory mode marker."""


class DenialCounts(MetadataRecord, declared_name='denial-counts'):
    """Tool denial counters recorded on the session."""


class AttributionSnapshot(MetadataRecord, declared_name='attribution-snapshot'):
    """Attribution snapshot metadata recorded on the session."""


class ObserverRef(MetadataRecord, declared_name='observer-ref'):
    """Observer reference metadata recorded on the session."""


class ResumeHeadVouch(MetadataRecord, declared_name='resume-head-vouch'):
    """Resume head checksum vouch recorded on the session."""


class ArtifactCommentMonitor(MetadataRecord, declared_name='artifact-comment-monitor'):
    """Artifact comment monitor state recorded on the session."""


class ArtifactAutoreactLedger(MetadataRecord, declared_name='artifact-autoreact-ledger'):
    """Artifact autoreact ledger metadata recorded on the session."""


class ReplMode(MetadataRecord, declared_name='repl-mode'):
    """REPL mode metadata recorded on the session."""


class HybridOrganization(MetadataRecord, declared_name='hybrid-organization'):
    """Hybrid organization metadata recorded on the session."""


class HostRow(MetadataRecord, declared_name='host-row'):
    """Host-side metadata row routed by agent."""


class ContentReplacement(MetadataRecord, declared_name='content-replacement'):
    """Content replacement metadata routed by agent."""


class SessionTag(MetadataRecord, declared_name='tag'):
    """Session tag metadata recorded on the session."""


class LocalCommandOutput(MetadataRecord, declared_name='local-command'):
    """A terminal-only slash command and its output."""


class HarnessNote(MetadataRecord, declared_name='harness-note'):
    """Text the harness adds for the model without a sender: reminders, skill bodies, image notes."""


class ForkContextReference(MetadataRecord, declared_name='fork-context-ref'):
    """A forked subagent starts from its parent's context, stored in the parent's transcript."""
    parentSessionId: str

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (HistoryNotice(f'Context inherited from session {self.parentSessionId} is not imported.'),)


class CustomTitle(MetadataRecord, declared_name='custom-title'):
    """The name a person gave the session."""
    customTitle: str

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (SessionFacts(title=ThreadText.external(self.customTitle)),)


class BridgeSession(MetadataRecord, declared_name='bridge-session'):
    """The session was opened to claude.ai by /remote-control; nothing here reaches the bus."""


class SessionOwner(MetadataRecord, declared_name='session-owner'):
    """The claude.ai account and organization that own the session; nothing here reaches the bus."""


class AgentName(MetadataRecord, declared_name='agent-name'):
    """The name the session runs under as an agent."""
    agentName: str

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (SessionFacts(title=ThreadText.external(self.agentName)),)


class ContinuedIn(MetadataRecord, declared_name='continued-in'):
    """The conversation went on in another session."""
    continuedInSessionId: str

    def updates(self, session: ClaudeSession) -> tuple[RuntimeUpdate, ...]:
        return (HistoryNotice(f'The conversation continued in session {self.continuedInSessionId}.'),)


CLAUDE_RECORD = WireModel.adapter(ClaudeRecord.declared_union())
