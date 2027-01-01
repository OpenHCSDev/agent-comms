"""Saved presentation facts: each declaration carries only its valid fields."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import Annotated, ClassVar, Self
from urllib.parse import quote

from metaclass_registry.declared_family import DeclaredFamily
from pydantic import JsonValue
from python_introspect.nominal.field_codec import (
    FieldCodec,
    MalformedRecord,
    WireBind,
    WireOmitDefault,
    projected,
)

from agent_comms.execution.history_view import Dated
from agent_comms.execution.imported_messages import (
    ImportedInput,
    ImportedMessage,
    ImportedReply,
    ImportedRequest,
)
from agent_comms.execution.pi_wire import PiOmitted, ReportedInputId
from agent_comms.execution.tool_results import (
    SENT_MESSAGE_MIME,
    NoSentMessage,
    NoToolDiff,
    ToolDiff,
    ToolText,
)
from agent_comms.execution.turn_item import NativeItemId, NativeTurnId
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.messages import Message
from agent_comms.messaging.routing import (
    MessageRoute,
    NoTurnRouting,
    Routing,
    TurnRouting,
)
from agent_comms.nominal.compact_text import CompactText
from agent_comms.nominal.field_codec import ActivityExclude, ToolCallId
from agent_comms.storage.recorded_time import EventTime, UnrecordedEventTime
from agent_comms.transport import tool_declaration
from agent_comms.ui_model.message_category import (
    AgentCategory,
    InboundCategory,
    MessageCategory,
    OtherCategory,
    OutboundCategory,
    ThinkingCategory,
    ToolCategory,
    UserCategory,
)


class ReadsPublishedMessages(ABC):
    @abstractmethod
    def sent_messages(
        self, references: Iterable[MessageReference]
    ) -> dict[MessageReference, Message]: ...


class SpokenTextWire:
    """Wire records or messages that may carry visible assistant words; most carry none."""

    def said(self) -> tuple[str, ...]:
        """What the model said to its reader here; most records carry none."""
        return ()


@dataclass(frozen=True, kw_only=True)
class TranscriptEvent(CompactText, Dated, DeclaredFamily, affix="Transcript"):
    category: ClassVar[type[MessageCategory]]
    position: int | NativeItemId
    timestamp: float
    ordinal: int = 0
    """This event's place among the events of its one source record; see RecordedEntry.project_messages."""

    def append_to(self, events: list[TranscriptEvent]) -> None:
        events.append(self)

    def sent_reports(self) -> tuple[SentTranscript, ...]:
        """The publication reports this event asks its source to qualify."""
        return ()

    def live_references(self) -> tuple[MessageReference, ...]:
        """Live bus message references this event displays, for batched file metadata reads."""
        return ()

    @staticmethod
    def _compact_excerpt(text: str, limit: int) -> str:
        clean = " ".join(text.split())
        if len(clean) <= limit:
            return clean
        return f"{clean[:limit].rstrip()}… ({len(clean)}c)"

    def started_calls(self) -> tuple[ToolCallId, ...]:
        """The tool rounds this event opens in reading order; most open none."""
        return ()

    def ended_calls(self) -> tuple[ToolCallId, ...]:
        return ()

    def take_assistant(self, events: list[TranscriptEvent], text: AssistantTranscript) -> None:
        """Assistant text after this event starts its own event."""
        events.append(text)

    def take_text(self, events: list[TranscriptEvent], text: LiveTextTranscript) -> None:
        """Live text after this event starts its own event."""
        events.append(text)

    def draft_suffix_to(self, current: TranscriptEvent) -> TranscriptEvent:
        """Only live text can grow in place across a draft update."""
        raise MalformedRecord("A draft update replaced a non-text event")

    def for_assigned_source(self, source, published: bool) -> TranscriptEvent | None:
        return self

    def assistant_parts(self) -> tuple[str, ...]:
        return ()

    def reply_window(self, window):
        """Input and system evidence do not start an assistant answer."""
        return window

    @property
    def answers_turn(self) -> bool:
        """Non-answer events do not clear a turn's opening questions."""
        return False

    def with_publications(self, publications: tuple[MessageReference, ...]) -> TranscriptEvent:
        return self

    def for_external_source(self, source: ReadsPublishedMessages) -> TranscriptEvent | None:
        return self

    def as_context(self) -> TranscriptEvent:
        """Non-text native evidence retains its own presentation declaration."""
        return self

    text_size: ClassVar[int] = 0
    native_inputs: ClassVar[frozenset[str]] = frozenset()
    incoming_sources: ClassVar[tuple[MessageReference, ...]] = ()

    def with_native_input(self, native_id: ReportedInputId | PiOmitted) -> TranscriptEvent:
        return self

    @property
    @abstractmethod
    def routed(self) -> bool:
        return False

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        """Non-conversation events produce no portable message."""

    def record_call(self, calls: dict[ToolCallId, OrderCall], since: float) -> None:
        """Only tool events change a unit's calls."""

    def without_tool_result(self, tool_name: str) -> TranscriptEvent:
        """A readback projection changes only result events owned by the named tool."""
        return self

    def edit_calls(self, thread: str, problem: str, since: float) -> tuple[tool_declaration.EditCall, ...]:
        return ()

    def selected_input(self, selected: tuple[TranscriptEvent, ...]) -> tuple[TranscriptEvent, ...]:
        """Only the recorded input stands for the messages its wake selected."""
        return (self,)

    def activity_items(self) -> tuple[TranscriptEvent, ...]:
        """Only conversation text opts into the bounded activity excerpt."""
        return ()

    def merge(self, other):
        """Return a replacement event only when this declaration supports streaming."""
        return None


@dataclass(frozen=True)
class TranscriptCoverage:
    """The incoming wire sequences and native inputs a run of events carries."""

    events: tuple[TranscriptEvent, ...]

    @property
    def sequences(self) -> frozenset[int]:
        return frozenset(source.seq for event in self.events
                         for source in event.incoming_sources if source.seq > 0)

    @property
    def native_inputs(self) -> frozenset[str]:
        return frozenset(native_id for event in self.events for native_id in event.native_inputs)


@dataclass(frozen=True, kw_only=True)
class RecordedTranscript(TranscriptEvent):
    routing: Routing = NoTurnRouting()


class TextSizedTranscriptEvent(TranscriptEvent, declared_name=None):
    """A transcript event whose text_size is the length of self.text."""

    @property
    def text_size(self) -> int:
        return len(self.text)


class TextTranscript(TextSizedTranscriptEvent):
    text: str

    @classmethod
    def at(cls, text: str, position: int | NativeItemId, timestamp: float) -> Self:
        return cls(text, position=position, timestamp=timestamp)

    def activity_items(self) -> tuple[TranscriptEvent, ...]:
        return (self,)

    @projected(view=ActivityExclude, name="text")
    def activity_text(self) -> str:
        return self.text[:TurnDigest.activity_excerpt_characters]

    @projected(view=ActivityExclude, name="text_characters")
    def activity_text_characters(self) -> int:
        return len(self.text)

    def as_context(self) -> ContextTranscript:
        return ContextTranscript(self.text, timestamp=self.timestamp, position=self.position)

    def _compact_tag(self) -> str:
        return f"[{self.declared_name}]"

    def compact_text(self) -> str:
        body = self._compact_excerpt(self.text, TurnDigest.activity_excerpt_characters)
        tag = self._compact_tag()
        return f"{tag} {body}" if body else tag

    starts_activity = True


@dataclass(frozen=True)
class NativeTextTranscript(TextTranscript, RecordedTranscript):
    text: Annotated[str, ActivityExclude()] = ""


class MarkdownTranscript(NativeTextTranscript):
    """Text whose body uses the shared Markdown preparation owner."""


class LiveTextTranscript(MarkdownTranscript):
    """Text that can continue streaming inside an already mounted presentation: a reply's and a
    thought's alike grow in place across draft updates."""

    def append_to(self, events: list[TranscriptEvent]) -> None:
        if events:
            events[-1].take_text(events, self)
        else:
            super().append_to(events)

    def take_text(self, events: list[TranscriptEvent], text: LiveTextTranscript) -> None:
        if self.merge(text) is None:
            super().take_text(events, text)
        else:
            events[-1] = replace(self, text=self.text + text.text)

    def draft_suffix_to(self, current: TranscriptEvent) -> TranscriptEvent:
        if self.merge(current) is None or not current.text.startswith(self.text):
            raise MalformedRecord("A draft update replaced live text")
        return replace(current, text=current.text[len(self.text):])

    def merge(self, other):
        # Dataclass equality proves all non-text facts, including routing,
        # still identify the same event. Distinct declarations never merge.
        if type(other) is not type(self):
            return None
        return other if replace(self, text=other.text) == other else None


class SilentTranscript(RecordedTranscript, declared_name=None):
    routed = False


class OutgoingRoute:
    """Route capability shared by native output and original wire projection."""

    @property
    def routed(self) -> bool:
        return self.routing.outgoing


class AgentTextTranscript(OutgoingRoute, LiveTextTranscript):
    """Native output that can continue streaming inside one mounted block."""

    unrouted_category: ClassVar[type[MessageCategory]] = AgentCategory

    @property
    def category(self) -> type[MessageCategory]:
        return OutboundCategory if self.routed else self.unrouted_category

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        ImportedReply(self.text).import_to(accept)


@dataclass(frozen=True, kw_only=True)
class IncomingTranscript(TextTranscript):
    @classmethod
    def of(cls, message: Message, *, reader: str) -> IncomingTranscript:
        return cls(message=message.envelope, reader=reader)

    def _compact_tag(self) -> str:
        return f"[incoming {self.message.sender} -> {self.message.target} #{self.message.seq}]"

    @property
    def category(self) -> type[MessageCategory]:
        return self.message.category

    message: Annotated[Message, ActivityExclude()]
    reader: str
    position: ClassVar[int]
    timestamp: ClassVar[float]

    def __post_init__(self) -> None:
        self.message.require_envelope()

    @projected(view=ActivityExclude)
    def position(self) -> int:
        return self.message.seq

    @property
    def text(self):
        return self.message.body

    @projected(view=ActivityExclude)
    def timestamp(self):
        return self.message.timestamp

    @projected(view=ActivityExclude)
    def source(self):
        return self.message.reference

    def live_references(self) -> tuple[MessageReference, ...]:
        return self.message.live_references()

    routed = True

    @property
    def routing(self):
        return TurnRouting((self.source,))

    @property
    def incoming_sources(self) -> tuple[MessageReference, ...]:
        return (self.source,)


@dataclass(frozen=True)
class UserTranscript(NativeTextTranscript):
    category = UserCategory
    native_id: ReportedInputId | PiOmitted = field(default_factory=PiOmitted, kw_only=True)

    def with_native_input(self, native_id: ReportedInputId | PiOmitted) -> UserTranscript:
        return replace(self, native_id=native_id)

    @property
    def native_inputs(self) -> frozenset[str]:
        return frozenset(self.native_id.present())

    @property
    def routed(self) -> bool:
        return self.routing.incoming

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        ImportedRequest(self.text).import_to(accept)

    def selected_input(self, selected: tuple[TranscriptEvent, ...]) -> tuple[TranscriptEvent, ...]:
        return selected

    def for_assigned_source(self, source, published: bool) -> TranscriptEvent | None:
        if not self.routed:
            return self
        requests = self.routing.requests
        originals = source.assignments(requests)
        remaining = tuple(reference for reference in requests if reference not in originals)
        if not remaining:
            return None
        return replace(self, routing=self.routing.with_requests(remaining))


class ModelOutput(RecordedTranscript, declared_name=None):
    """Assistant text, thinking and tool output close the window for new automatic reply routes."""

    def reply_window(self, window):
        return window.answering()


class NarrationTranscript(ModelOutput, AgentTextTranscript):
    """Visible assistant progress closes the window for new automatic replies but is not an answer or DM final."""


class AssistantTranscript(ModelOutput, AgentTextTranscript):
    @property
    def answers_turn(self) -> bool:
        return bool(self.text)

    def append_to(self, events: list[TranscriptEvent]) -> None:
        # The event before it decides whether assistant text continues it.
        if events:
            events[-1].take_assistant(events, self)
        else:
            super().append_to(events)

    def take_assistant(self, events: list[TranscriptEvent], text: AssistantTranscript) -> None:
        events[-1] = replace(self, text=self.text + text.text)

    def for_assigned_source(self, source, published: bool) -> TranscriptEvent | None:
        return None if published else self

    def assistant_parts(self) -> tuple[str, ...]:
        return (self.text,)

    def with_publications(self, publications: tuple[MessageReference, ...]) -> AssistantTranscript:
        return replace(self, routing=TurnRouting(publications=publications))

    def for_external_source(self, source: ReadsPublishedMessages) -> TranscriptEvent | None:
        references = self.routing.publications
        published = bool(references) and source.sent_messages(references).keys() >= set(references)
        return self.for_assigned_source(source, published)


class NoticeTranscript(AgentTextTranscript):
    unrouted_category = OtherCategory

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        """System notices are not conversation replies."""

    def as_context(self) -> NoticeTranscript:
        # Native failures remain visible notices, including bounded triage.
        return self


@dataclass(frozen=True)
class ForkOriginTranscript(NoticeTranscript):
    """The declared first row before a fork's recorded history."""

    position: ClassVar[int] = -2


@dataclass(frozen=True)
class ForkTaskTranscript(UserTranscript):
    """The declared task row following a fork's origin."""

    position: ClassVar[int] = -1


@dataclass(frozen=True, kw_only=True)
class SentTranscript(OutgoingRoute, MarkdownTranscript):
    """One immutable original wire row, separate from native assistant output."""

    source: MessageReference = field()
    position: ClassVar[int]
    routed = True
    category = OutboundCategory

    @property
    def position(self) -> int:
        return self.source.seq

    def sent_reports(self) -> tuple[SentTranscript, ...]:
        return (self,)

    def result_parts(self, otherwise: tuple) -> tuple[SentTranscript, ...]:
        return (self,)

    def tool_content(self, tool_call_id):
        """Encode the Send report only at its actual ACP output boundary."""
        return {"type": "content", "content": {
            "type": "resource", "resource": {
                "uri": f"agent-comms:///messages/{self.source.seq}/{quote(self.source.message_id, safe='')}",
                "mimeType": SENT_MESSAGE_MIME,
                "text": json.dumps(FieldCodec.encode(self)),
            },
        }}

    @classmethod
    def from_message(cls, message):
        return cls(message.body, timestamp=message.timestamp, source=message.reference,
                   routing=TurnRouting(reply=MessageRoute(message.sender, (message.target,))))

    def matches(self, message: Message) -> bool:
        """A report stands for an original wire message only when it is that message's report."""
        return self == type(self).from_message(message)


class ThinkingTranscript(ModelOutput, SilentTranscript, LiveTextTranscript):
    category = ThinkingCategory

    @property
    def starts_activity(self) -> bool:
        return bool(self.text.strip())

    def activity_items(self) -> tuple[TranscriptEvent, ...]:
        return (self,) if self.starts_activity else ()


class ContextTranscript(SilentTranscript, NativeTextTranscript):
    category = InboundCategory

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        ImportedInput(self.text).import_to(accept)


@dataclass(frozen=True, kw_only=True)
class ToolTranscript(ModelOutput, SilentTranscript):
    category = ToolCategory
    tool_call_id: ToolCallId
    tool_name: str

    @property
    def title(self) -> str:
        return tool_declaration.ToolDeclaration.caption(self.tool_name, tool_declaration.NoToolRecord())

    @property
    def kind(self) -> type[tool_declaration.ToolAction]:
        return tool_declaration.ToolDeclaration.for_name(self.tool_name).declared_action()


@dataclass(frozen=True, kw_only=True)
class ToolStartTranscript(ToolTranscript):
    def started_calls(self) -> tuple[ToolCallId, ...]:
        return (self.tool_call_id,)

    def edit_calls(self, thread: str, problem: str, since: float) -> tuple[tool_declaration.EditCall, ...]:
        if self.before(since):
            return ()
        return self.tool.edit_calls(
            self.tool_call_id, EventTime.capture(self.timestamp), thread, problem)

    raw_input: dict[str, JsonValue] = field(default_factory=dict)  # as the CLI sent it, for history
    tool: Annotated[
        tool_declaration.ToolDeclaration | tool_declaration.NoToolRecord,
        WireOmitDefault(),
        WireBind({"call_id": "tool_call_id"}),
    ] = tool_declaration.NoToolRecord()

    @property
    def title(self) -> str:
        return tool_declaration.ToolDeclaration.caption(self.tool_name, self.tool)

    def record_call(self, calls: dict[ToolCallId, OrderCall], since: float) -> None:
        """A call recorded before ``since`` is not work since then."""
        if not self.before(since):
            digest = self.tool.call_digest(self.tool_name, self.raw_input)
            calls[self.tool_call_id] = OrderCall(
                self.tool_call_id, self.tool_name, digest, RunningCallState)

    def compact_text(self) -> str:
        digest = self.tool.call_digest(self.tool_name, self.raw_input)
        return f"[tool_start] {self._compact_excerpt(digest, TurnDigest.activity_call_characters)}"

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        ImportedInput(f"[Historical tool call: {self.tool_name}]\n"
                      + json.dumps(self.raw_input, ensure_ascii=False)).import_to(accept)


@dataclass(frozen=True)
class ToolCallHeader:
    """Shared tool-call identity and transcript-start projection."""

    id: ToolCallId
    name: str
    arguments: object

    @property
    def tool_record(self) -> tool_declaration.ToolDeclaration | tool_declaration.NoToolRecord:
        return tool_declaration.NoToolRecord()

    def started(
        self,
        position: int | NativeItemId,
        timestamp: float,
    ) -> ToolStartTranscript:
        return ToolStartTranscript(
            position=position,
            timestamp=timestamp,
            tool_call_id=self.id,
            tool_name=self.name,
            raw_input=self.arguments,  # type: ignore[arg-type]
            tool=self.tool_record,
        )


@dataclass(frozen=True, kw_only=True)
class ToolEndTranscript(TextSizedTranscriptEvent, ToolTranscript):
    def sent_reports(self) -> tuple[SentTranscript, ...]:
        return self.sent_message.sent_reports()

    def ended_calls(self) -> tuple[ToolCallId, ...]:
        return (self.tool_call_id,)

    @staticmethod
    def parts_for(text, diff=NoToolDiff(), sent_message=NoSentMessage()):
        """The result owner selects its contents once, before transport or paint."""
        return sent_message.result_parts(diff.parts() + ((ToolText(text),) if text else ()))

    @property
    def result_parts(self):
        return self.parts_for(self.text, self.diff, self.sent_message)

    def without_tool_result(self, tool_name: str) -> TranscriptEvent:
        """A tool never embeds a prior rendering of its own transcript read.

        The call, arguments, result identity and success state remain in the turn.  Only the
        recursively derived readback text is absent; it is not an independent source event.
        """
        return replace(self, text="") if self.tool_name == tool_name else self

    def record_call(self, calls: dict[ToolCallId, OrderCall], since: float) -> None:
        if self.tool_call_id in calls:
            calls[self.tool_call_id] = replace(
                calls[self.tool_call_id], state=SucceededCallState if self.ok else FailedCallState)

    def compact_text(self) -> str:
        status = "ok" if self.ok else "FAILED"
        body = self._compact_excerpt(self.text, TurnDigest.activity_excerpt_characters)
        head = f"[tool_end {status}] {self.tool_name}"
        return f"{head}: {body}" if body else head

    def import_to(self, accept: Callable[[ImportedMessage], None]) -> None:
        outcome = "" if self.ok else ", failed"
        ImportedInput(f"[Historical tool result{outcome}]\n{self.text}").import_to(accept)

    text: str = ""
    ok: bool = True
    diff: Annotated[ToolDiff | NoToolDiff, WireOmitDefault()] = NoToolDiff()
    sent_message: Annotated[SentTranscript | NoSentMessage, WireOmitDefault()] = (
        NoSentMessage()
    )


class CallState(DeclaredFamily, affix="CallState"):
    """Where one tool call stands in its unit's records."""

    @classmethod
    def repeats_failure(cls, current: OrderCall, previous: OrderCall) -> bool:
        """Only a failure can repeat one: a call still running or that succeeded repeats nothing."""
        return False

    @classmethod
    def same_failed_digest(cls, current: str, previous: str) -> bool:
        """The previous call, asked by a failed one: only a failure is the same failure."""
        return False


class RunningCallState(CallState):
    """Started; no result is recorded yet."""


class SucceededCallState(CallState):
    pass


class FailedCallState(CallState):
    @classmethod
    def repeats_failure(cls, current: OrderCall, previous: OrderCall) -> bool:
        return previous.state.same_failed_digest(current.digest, previous.digest)

    @classmethod
    def same_failed_digest(cls, current: str, previous: str) -> bool:
        return current == previous


@dataclass(frozen=True)
class OrderCall(CompactText):
    tool_call_id: ToolCallId
    tool_name: str
    digest: str
    state: type[CallState]

    def repeats_failure(self, previous: OrderCall) -> bool:
        """This call failed the same way the previous one did."""
        return self.state.repeats_failure(self, previous)

    def compact_text(self) -> str:
        summary = " ".join(self.digest.split())
        if not summary.startswith(self.tool_name):
            summary = f"{self.tool_name} {summary}".strip()
        limit = TurnDigest.activity_call_characters
        if len(summary) > limit:
            summary = f"{summary[:limit].rstrip()}…"
        return f"[{self.state.declared_name}] {summary}"


@dataclass(frozen=True)
class TurnDigest:
    """One turn's events in their recorded order, read from the unit's own records."""

    turn_id: NativeTurnId
    events: Annotated[tuple[TranscriptEvent, ...], ActivityExclude()]

    activity_excerpt_characters: ClassVar[int] = 200
    activity_call_characters: ClassVar[int] = 100
    activity_text_limit: ClassVar[int] = 4
    activity_call_limit: ClassVar[int] = 5

    def compact_activity(self) -> str:
        lines = [f"turn {self.turn_id} ({len(self.events)} events):"]
        for item in self.activity_events:
            lines.append(f"  {item.compact_text()}")
        if calls := self.activity_calls:
            lines.append("  calls:")
            for call in calls:
                lines.append(f"  - {call.compact_text()}")
        return "\n".join(lines)

    @projected(view=ActivityExclude, name="events")
    def activity_events(self) -> tuple[TranscriptEvent, ...]:
        """Keep the request and the newest conversation text; omit raw tool results."""
        items = tuple(item for event in self.events for item in event.activity_items())
        if len(items) <= self.activity_text_limit:
            return items
        return items[:1] + items[-(self.activity_text_limit - 1):]

    @projected(view=ActivityExclude, name="calls_started")
    def activity_calls(self) -> tuple[OrderCall, ...]:
        """Use the existing call owner for digests and final recorded outcomes."""
        calls: dict[ToolCallId, OrderCall] = {}
        for event in self.events:
            event.record_call(calls, float("-inf"))
        return tuple(replace(call, digest=call.digest[:self.activity_excerpt_characters])
                     for call in tuple(calls.values())[-self.activity_call_limit:])

    @projected(view=ActivityExclude, name="original_event_count")
    def activity_event_count(self) -> int:
        return len(self.events)

    def with_selected(self, selected: tuple[TranscriptEvent, ...]) -> TurnDigest:
        """The selected messages stand where the frame rendered around them was recorded; the
        stored frame stays the evidence of what the model saw."""
        return replace(self, events=tuple(
            kept for event in self.events for kept in event.selected_input(selected)))

    def without_tool_results(self, tool_name: str) -> TurnDigest:
        """Retain a tool's historical round without recursively embedding its derived view."""
        return replace(
            self,
            events=tuple(event.without_tool_result(tool_name) for event in self.events),
        )

    def before(self, at: float) -> bool:
        """The turn's last recorded event precedes ``at``; an empty turn is never before."""
        return bool(self.events) and self.events[-1].before(at)

    @property
    def start(self) -> EventTime:
        """The source-recorded first event, or an explicitly unrecorded start.

        Eventless external items store positions but no timestamp. Reading one must
        not invent a time from that position or from the current clock.
        """
        return EventTime.capture(self.events[0].timestamp) if self.events else UnrecordedEventTime()

    def starts_before(self, at: float) -> bool:
        return self.start.before(at)
