"""Declared Comms facts carried by the external ACP metadata envelope.

These records are shared with the paired Toad client. They describe observations;
they never authorize a native send, restore a queue, or replay an UNKNOWN input.
"""

from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass, field, replace
from typing import Annotated, Callable, ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily
from python_introspect.nominal.field_codec import (
    FieldCodec,
    MalformedRecord,
    WireName,
    WireOmitDefault,
)

from agent_comms.execution.acp_failure import (
    BackendDeliveryFailure,
)
from agent_comms.execution.acp_failure import (
    InputFailedUpdate as InputFailedUpdate,
)
from agent_comms.execution.acp_failure import (
    RequestFailedUpdate as RequestFailedUpdate,
)
from agent_comms.execution.agent_events import CompactionEvent
from agent_comms.execution.context_reading import ContextReading
from agent_comms.execution.input_attempt import InputAttempt
from agent_comms.execution.input_key import IdentifiableUpdate
from agent_comms.execution.input_origin import InputOrigin, UnattributedInputOrigin
from agent_comms.execution.native_output import NativeOutputScope
from agent_comms.execution.native_runtime_input import CurrentNativeCursor
from agent_comms.execution.owner_protocol import IncompatibleOwner
from agent_comms.execution.pi_wire import McpLiveAcknowledgement
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.queue_publication import QueuePublication
from agent_comms.execution.reported_turn import ReportedTurn, ReportedTurnState
from agent_comms.execution.session_updates import AgentCommsUpdate, UpdateBatch
from agent_comms.execution.transcript_sources import DraftFold, TranscriptCursor
from agent_comms.execution.turn_context import ContextManifest
from agent_comms.execution.turn_inbox import SendNow, TurnInbox
from agent_comms.execution.turn_lease import TurnState
from agent_comms.nominal.field_codec import (
    AcpSessionId,
    AssignmentId,
    ClaimId,
    InputId,
    MessageId,
    TurnId,
)
from agent_comms.planning.goal_presentation import GoalExecutionControls, GoalSnapshot
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_connection import ThreadConnection
from agent_comms.registry.thread_identity import ClaimedIdentity, ThreadIncarnation
from agent_comms.registry.thread_model import ThreadModel
from agent_comms.transcript.transcript_drafts import NoDraft
from agent_comms.transcript.transcript_wire import (
    CapturedTranscriptRead,
    LivePageSource,
    NativeCommittedPrefix,
    PageSource,
    TranscriptPage,
    TranscriptReadIdentity,
)
from agent_comms.transport.attachment_scope import AttachmentScope, CursorScope, LiveAttachmentScope
from agent_comms.transport.tool_result import ToolResult
from agent_comms.working_memory.working_memory_labels import ModelLabel


@dataclass(frozen=True)
class ContextAnnotatedUpdate(AgentCommsUpdate):
    context: ContextManifest
    labels: tuple[ModelLabel, ...]


@dataclass(frozen=True)
class TurnChangedUpdate(AgentCommsUpdate):
    state: TurnState


@dataclass(frozen=True)
class TextNoticeUpdate(AgentCommsUpdate):
    """The accompanying ACP text is one complete standalone notice."""


@dataclass(frozen=True)
class TranscriptChangedUpdate(AgentCommsUpdate):
    cursor: TranscriptCursor


class ClaimBlockedFailure(BackendDeliveryFailure):
    """A human claim held the input; presented as every delivery failure is, a refusal that
    restores the draft. Toad's 62e938ce deleted delivery_blocked: a lock no state leaves."""


@dataclass(frozen=True)
class UpdateMetadata:
    """An ACP ``_meta`` object carrying one batch of Comms updates."""

    batch: Annotated[UpdateBatch, WireName("agentComms")]

    @classmethod
    def of(cls, *updates: AgentCommsUpdate) -> UpdateMetadata:
        return cls(UpdateBatch(updates))


@dataclass(frozen=True)
class GoalSnapshotReply(ToolResult, GoalSnapshot):
    """A goal request's reply: the owner's goal snapshot and its turn state."""

    execution: Annotated[GoalExecutionControls, WireName("goalExecution")]
    meta: Annotated[UpdateMetadata, WireName("_meta")]


def decode_updates(metadata: object) -> tuple[AgentCommsUpdate, ...]:
    """Decode facts once at ACP ingress, rejecting unknown kinds and fields."""
    if metadata is None:
        return ()
    if not isinstance(metadata, dict):
        raise MalformedRecord("ACP metadata must be an object")
    if "agentComms" not in metadata:
        return ()
    extension = metadata["agentComms"]
    if not isinstance(extension, dict):
        raise ValueError("Comms metadata must be an object")
    return FieldCodec.decode(UpdateBatch, extension).updates


class CursorObservation(DeclaredFamily, affix="CursorObservation"):
    """Read-only history evidence, never an input/send capability."""

    @property
    @abstractmethod
    def status(self) -> str: ...

    def validate_scope(self, scope: CursorScope) -> None:
        pass

    @property
    def needs_refresh(self) -> bool:
        return False


class StaleCursorObservation(CursorObservation, declared_name=None):
    """A cursor observation that requires a refresh."""

    @property
    def needs_refresh(self) -> bool:
        return True


class UnavailableExtensionStatus:
    """An ACP extension status that reports unavailable."""

    @property
    def status(self) -> str:
        return "unavailable"


@dataclass(frozen=True)
class UnavailableCursorObservation(UnavailableExtensionStatus, StaleCursorObservation):
    pass


@dataclass(frozen=True)
class EmptyCursorObservation(StaleCursorObservation):
    @property
    def status(self) -> str:
        return "none"


@dataclass(frozen=True)
class VerifiedCursorObservation(CursorObservation):
    cursor: CurrentNativeCursor

    @property
    def status(self) -> str:
        return "proven" if self.cursor.injected_seq else "coverage_only"

    def validate_scope(self, scope: CursorScope) -> None:
        scope = scope.require_live()
        cursor = self.cursor
        if (
            cursor.wire_root_id != scope.wire_root_id
            or cursor.recipient_lookup != scope.claimed_identity.incarnation.lookup
            or cursor.owner_claimed_generation != scope.claimed_generation
            or not 0 <= cursor.injected_seq <= cursor.covered_seq
        ):
            raise ValueError("Cursor observation does not belong to its scope")


class FieldCodecDigested:
    """Records whose digest is derived directly from their declared FieldCodec encoding."""

    __slots__ = ()

    @property
    def digest(self) -> str:
        return FieldCodec.digest(self)


@dataclass(frozen=True)
class CursorEnvelope(FieldCodecDigested):
    scope: CursorScope
    revision: int
    observation: CursorObservation

    def __post_init__(self):
        if self.revision <= 0:
            raise ValueError("A cursor observation requires a positive revision")
        self.observation.validate_scope(self.scope)

    @property
    def status(self) -> str:
        return self.observation.status

    def same_observation(self, other: CursorEnvelope) -> bool:
        """Publication equality excludes only the local observation revision."""
        return self.scope == other.scope and self.observation == other.observation


@dataclass(frozen=True)
class CursorAdvancedUpdate(AgentCommsUpdate):
    envelope: CursorEnvelope
    selected_status: str | None = None

    def for_session(self, session_id: AcpSessionId) -> CursorAdvancedUpdate:
        return replace(self, envelope=replace(
            self.envelope, scope=self.envelope.scope.for_session(session_id)))


class QueueScope(AttachmentScope):
    @classmethod
    def empty_scope(cls):
        return NoQueueScope()

    @classmethod
    def record_type(cls):
        return LiveQueueScope

    def projection(self, queued, restored) -> QueueProjection:
        return UnavailableQueueProjection()

    def validate_scope(self, projection: QueueProjection) -> None:
        projection.without_scope()

    def start_revision(self, inputs: QueuePublication, session_id: AcpSessionId) -> int | None:
        return None

    def accepts_request(self, projection: QueueProjection) -> bool:
        return True

    def post_unidentified(self, sink, update: InputStartedUpdate) -> None:
        """A start with no live queue posts as an unidentified input."""
        sink.post_unidentified(update)


@dataclass(frozen=True)
class NoQueueScope(QueueScope):
    pass


@dataclass(frozen=True)
class LiveQueueScope(QueueScope, LiveAttachmentScope):

    @property
    def logical_key(self):
        return (self.session_id,)

    def projection(self, queued, restored) -> QueueProjection:
        items = tuple(row for item in queued for row in item.queue_items(self))
        previous = tuple(row for item in restored for row in item.queue_items(self))
        rows = items + previous
        try:
            for row in rows:
                row.preview.encode("utf-8")
        except UnicodeError:
            return UnavailableQueueProjection()
        return AvailableQueueProjection(items, previous)

    def validate_scope(self, projection: QueueProjection) -> None:
        pass

    def start_revision(self, inputs: QueuePublication, session_id: AcpSessionId) -> int:
        return inputs.next_revision(session_id)

    def accepts_request(self, projection: QueueProjection) -> bool:
        return projection.status == 'available'

    def post_unidentified(self, sink, update: InputStartedUpdate) -> None:
        pass


@dataclass(frozen=True)
class QueueItem:
    """Exact accepted identity with display-only text, never a resubmission body."""

    input_id: InputId
    preview: str

    @staticmethod
    def summarize(text: str) -> str:
        """The queue summary's single-line preview; original content stays with its input."""
        return " ".join(text.split())[:100]

    @classmethod
    def from_input(cls, input_id: InputId, text: str) -> QueueItem:
        return cls(input_id, cls.summarize(text))


class QueueProjection(DeclaredFamily, affix="QueueProjection"):
    items: ClassVar[tuple[QueueItem, ...]] = ()
    restored: ClassVar[tuple[QueueItem, ...]] = ()

    @property
    @abstractmethod
    def status(self) -> str | None: ...

    @abstractmethod
    def feedback(self, supported: bool) -> str: ...

    def without_scope(self) -> None:
        """Do not offer queue access while its state is missing or still loading."""

    def input_identity(self, acquire_scope: Callable[[], LiveAttachmentScope]) -> ClaimedIdentity:
        """Refuse input until the queue's current state has been read."""
        raise ValueError(self.feedback(True))


@dataclass(frozen=True)
class PendingQueueProjection(QueueProjection):
    @property
    def status(self) -> None:
        return None

    def feedback(self, supported: bool) -> str:
        return "Checking input queue…" if supported else ""


@dataclass(frozen=True)
class UnavailableQueueProjection(UnavailableExtensionStatus, QueueProjection):
    def feedback(self, supported: bool) -> str:
        return "Remote queue unavailable (input status unchanged)"


@dataclass(frozen=True)
class HistoryOnlyQueueProjection(UnavailableQueueProjection):
    """The owner runs another Core, so this client cannot queue its input."""

    owner: IncompatibleOwner

    def feedback(self, supported: bool) -> str:
        return self.owner.line()


@dataclass(frozen=True)
class AvailableQueueProjection(QueueProjection):
    items: tuple[QueueItem, ...] = ()
    restored: tuple[QueueItem, ...] = ()

    @property
    def status(self) -> str:
        return "available"

    def feedback(self, supported: bool) -> str:
        return ""

    def without_scope(self) -> None:
        raise ValueError('Available input queue has no original attachment scope.')

    def input_identity(self, acquire_scope: Callable[[], LiveAttachmentScope]) -> ClaimedIdentity:
        return acquire_scope().claimed_identity


class SessionScopedUpdate(AgentCommsUpdate, declared_name=None):
    """An agent-comms update scoped to a session."""

    def for_session(self, session_id: AcpSessionId) -> Self:
        return replace(self, scope=self.scope.for_session(session_id))


@dataclass(frozen=True)
class QueueChangedUpdate(FieldCodecDigested, SessionScopedUpdate):
    scope: QueueScope
    revision: int
    projection: QueueProjection

    def __post_init__(self):
        self.scope.validate_scope(self.projection)

    @property
    def status(self) -> str | None:
        return self.projection.status


@dataclass(frozen=True)
class InputStartedUpdate(SessionScopedUpdate, IdentifiableUpdate, declared_name=None):
    text: str | None
    scope: QueueScope
    revision: int | None
    native_id: InputId

    def queue_started(
        self, receive: Callable[[IdentifiedInputStarted], tuple[IdentifiedInputStarted, ...]],
    ) -> tuple[IdentifiedInputStarted, ...]:
        return ()

    def identified(self, input_id: InputId) -> IdentifiedInputStarted:
        return IdentifiedInputStarted(
            self.text, self.scope, self.revision, self.native_id, input_id,
        )

    def started_request(self, input_id: InputId) -> bool:
        return False

    def post_unidentified(self, sink) -> None:
        pass


@dataclass(frozen=True)
class IdentifiedInputStarted(InputStartedUpdate):
    input_id: InputId

    def queue_started(
        self, receive: Callable[[IdentifiedInputStarted], tuple[IdentifiedInputStarted, ...]],
    ) -> tuple[IdentifiedInputStarted, ...]:
        return receive(self)

    def started_request(self, input_id: InputId) -> bool:
        return self.input_id == input_id


@dataclass(frozen=True)
class UnidentifiedInputStarted(InputStartedUpdate):
    def post_unidentified(self, sink) -> None:
        self.scope.post_unidentified(sink, self)


@dataclass(frozen=True)
class CoordinationChangedUpdate(AgentCommsUpdate, ToolResult):
    """One thread's configuration and connection, as every frontend shows it.

    ``model`` is the pick a model picker marks current; ``declared_model`` is the model the
    thread is declared with, which a pick forks from when it crosses providers
    (``ModelSelection.crosses_provider_from``); ``connection`` holds the model running now
    and what runs it, for the status line and the Coordination panel."""

    thread: ThreadIncarnation
    wire_root: str
    owner: ProcessIdentity
    worktree: Checkout
    model: str
    thinking_level: str | None
    title: str
    context_usage: ContextReading
    declared_model: ThreadModel
    connection: ThreadConnection

    @property
    def status_label(self) -> str:
        return " · ".join(
            (self.connection.running_model.picker_label(), *self.context_usage.label_parts()))

    def connection_lines(self) -> tuple[str, ...]:
        """The Coordination panel's details: what runs the thread, then its context use."""
        return (
            *self.connection.connection_lines(self.worktree),
            f"Context: {' · '.join(self.context_usage.label_parts()) or 'not reported'}",
        )


@dataclass(frozen=True)
class GoalChangedUpdate(GoalSnapshot, AgentCommsUpdate):
    """The goal snapshot after a change, announced to the session."""


@dataclass(frozen=True)
class CompactionChangedUpdate(AgentCommsUpdate):
    event: CompactionEvent


@dataclass(frozen=True)
class CompactionCommittedUpdate(AgentCommsUpdate):
    """The /compact reply: the runtime placed this summary."""

    summary: str


@dataclass(frozen=True)
class NativeRoundCommittedUpdate(AgentCommsUpdate):
    identity: NativeCommittedPrefix


@dataclass(frozen=True)
class NativeOutputCommittedUpdate(AgentCommsUpdate):
    identity: NativeCommittedPrefix
    output: NativeOutputScope


@dataclass(frozen=True)
class TranscriptDraftUpdate(AgentCommsUpdate):
    """Current draft beside an unchanged, already published transcript page."""

    identity: TranscriptReadIdentity
    draft: DraftFold | NoDraft


@dataclass(frozen=True)
class TranscriptSnapshotUpdate(AgentCommsUpdate, ToolResult):
    page: TranscriptPage
    identity: TranscriptReadIdentity
    draft: DraftFold | NoDraft = NoDraft()

    @classmethod
    def from_read(cls, read: CapturedTranscriptRead) -> Self:
        page, draft = read.read_snapshot()
        return cls(page, read.identity, draft)

    @classmethod
    def capture(cls, transcripts, name, *, page_source: PageSource = LivePageSource()):
        """Publish the page together with the source witness that read it."""
        read = transcripts.capture_page_read(name, page_source=page_source)
        return cls.from_read(read)


@dataclass(frozen=True)
class InputDeliveryChangedUpdate(AgentCommsUpdate):
    pass


@dataclass(frozen=True)
class McpClientAcknowledgementUpdate(AgentCommsUpdate, declared_name="mcp_client_receipt"):
    turn_id: TurnId
    acknowledgement: Annotated[McpLiveAcknowledgement, WireName("receipt")]

    def matches_turn(self, turn: ReportedTurnState) -> bool:
        return ReportedTurn(self.turn_id).reports(turn)


class CommsRequest(DeclaredFamily, affix="Request"):
    """One owner command decoded at ACP ingress, never a bag of control flags."""

    @property
    def draft_text(self) -> str | None:
        return None


@dataclass(frozen=True)
class PromptRequest(CommsRequest):
    user_text: str | None = None
    defer_display: bool = False
    input_id: InputId = field(default_factory=InputId.mint)
    origin: Annotated[InputOrigin, WireOmitDefault()] = field(
        default_factory=UnattributedInputOrigin, kw_only=True
    )

    @property
    def draft_text(self) -> str | None:
        return self.user_text

    @abstractmethod
    def enqueue_control(self, inbox: TurnInbox, input_id: InputId) -> None: ...

    async def publish_acceptance(
        self, inputs: QueuePublication, session_id: AcpSessionId, *,
        presentation_session_id: AcpSessionId,
    ) -> None:
        await inputs.emit_queue_state(
            session_id, presentation_session_id=presentation_session_id,
        )


class QueuePromptRequest(PromptRequest):
    def enqueue_control(self, inbox: TurnInbox, input_id: InputId) -> None:
        pass


class SteerPromptRequest(PromptRequest):
    def enqueue_control(self, inbox: TurnInbox, input_id: InputId) -> None:
        inbox.put_nowait(SendNow((input_id,)))


@dataclass(frozen=True)
class ClearQueueRequest(CommsRequest):
    pass


@dataclass(frozen=True)
class SendNowRequest(CommsRequest):
    pass


@dataclass(frozen=True)
class CompactRequest(CommsRequest):
    instructions: str | None = None

    def __post_init__(self):
        if self.instructions is not None and len(self.instructions.strip()) > 2000:
            raise ValueError("Compaction instructions are too long")


@dataclass(frozen=True, kw_only=True)
class SelectedWriteSource:
    """Which message and resource a selected write answers: declared once, inherited by
    both the request (wire input) and the intent (stored plan)."""

    source_seq: int
    source_message_id: MessageId
    resource: str


@dataclass(frozen=True, kw_only=True)
class SelectedWriteRequest(SelectedWriteSource, CommsRequest):
    contents: str

    def __post_init__(self):
        if self.source_seq <= 0 or not self.resource:
            raise ValueError("Selected write requires actual source and resource identity")


@dataclass(frozen=True)
class SelectedWriteAcceptedUpdate(AgentCommsUpdate):
    operation_id: ClaimId
    source_seq: int
    claim_id: AssignmentId


@dataclass(frozen=True)
class CommsMetadata:
    """The ``agentComms`` object inside ACP ``_meta``: exactly one declared request,
    decoded strictly, so an unknown or missing key refuses by name."""

    request: CommsRequest


def encode_request(request: CommsRequest) -> dict:
    return {"agentComms": FieldCodec.encode(CommsMetadata(request))}


def decode_request(metadata: object = None, **expanded) -> CommsRequest:
    """ACP SDK keyword expansion is normalized here, once, before dispatch."""
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise MalformedRecord("ACP metadata must be an object")
    extension = expanded.get("agentComms", metadata.get("agentComms"))
    if extension is None:
        return QueuePromptRequest()
    return FieldCodec.decode(CommsMetadata, extension).request


@dataclass(frozen=True)
class PromptCancelledUpdate(AgentCommsUpdate):
    input_state: type[InputAttempt] | None

    @property
    def feedback(self):
        return InputAttempt.reported(self.input_state).cancellation_feedback
