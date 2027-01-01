"""Codex's JSON protocol boundary and its transcript meanings.

Wire tags belong to Codex. Each decoded item supplies its own Core presentation;
consumers neither inspect JSON fields nor rediscover what kind of item it is.
"""
from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from asyncio import Future
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, ClassVar, Generic, Literal, TypeVar, cast

from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember
from pydantic import (
    Field,
    JsonValue,
    SerializeAsAny,
    ValidateAs,
    field_validator,
)
from python_introspect.nominal.field_codec import FieldCodec, boundary_decoder

from agent_comms.cli_bridges.cli_protocol import Declared, TaggedWire
from agent_comms.cli_bridges.harness_delivery_states import ObservedBridgeInput, SentInputMonitor
from agent_comms.cli_bridges.harness_questions import (
    AsksPerson,
    HarnessQuestions,
    IgnoredQuestions,
    OnceOrReject,
)
from agent_comms.cli_bridges.runtime_updates import (
    AppendDraftItem,
    CompletedItem,
    DraftAccumulator,
    FailedTurn,
    FinishedTurn,
    PageItem,
    ParagraphDraft,
    PresentableDraft,
    PublishedPage,
    RuntimeUpdate,
    StartedItem,
    TextDraft,
    ToolDraft,
    TurnEnded,
    TurnStarted,
)
from agent_comms.cli_bridges.shared import BridgeInputObserved
from agent_comms.cli_bridges.tool_calls import DecodedToolCall, ToolCall
from agent_comms.cli_bridges.usage_reading import RateLimits
from agent_comms.cli_bridges.wire_models import DeclaredWireFamily, WireModel
from agent_comms.execution.import_sink import ImportSink
from agent_comms.execution.imported_messages import ImportedRequest
from agent_comms.execution.provider_records import CodelessProviderDiagnosticError
from agent_comms.execution.questions import (
    ChoiceField,
    FormField,
    FormQuestion,
    Question,
    TextField,
)
from agent_comms.execution.tool_results import NoToolDiff, ToolDiff
from agent_comms.execution.turn_context import ContextSegment, RetainedInstructions, SegmentManifest
from agent_comms.execution.turn_item import NamedSourceTurn, NativeItemId, NativeTurnId
from agent_comms.execution.turn_phase import (
    CompactionPhase,
    ModelWaitPhase,
    ToolRunningPhase,
    TurnPhase,
)
from agent_comms.nominal.field_codec import MessageId, ToolCallId
from agent_comms.storage.recorded_time import EventTime, UnrecordedEventTime
from agent_comms.transcript.external_transcript_rows import EarlierPage, NoEarlierPage
from agent_comms.transcript.transcript_events import (
    AssistantTranscript,
    NoticeTranscript,
    ThinkingTranscript,
    ToolEndTranscript,
    TranscriptEvent,
    UserTranscript,
)
from agent_comms.transport.native_tools import FilePatchTool
from agent_comms.transport.tool_declaration import ToolDeclaration


@dataclass(frozen=True)
class ContextInputMonitor(SentInputMonitor):
    """The original delivery attempt also records its supplied instruction sources."""

    instructions: tuple[SegmentManifest, ...]

    def remember_received(self, bridge: RetainedInstructions[ContextSegment]) -> None:
        for instruction in self.instructions:
            instruction.remember_received(bridge)


@dataclass(frozen=True)
class ContextReplacedItem(CompletedItem):
    """A completed harness compaction invalidates receipts, not an attempted one."""

    async def observed(self, bridge: RetainedInstructions[ContextSegment]) -> RuntimeUpdate:
        bridge.forget_context()
        return self


class UserInput(TaggedWire, affix=""):
    label: ClassVar[str]

    @property
    def display(self) -> str:
        return self.label


class TextDisplay(WireModel):
    text: str

    @property
    def display(self) -> str:
        return self.text


class TextInput(TextDisplay, UserInput, declared_name='text'):
    pass


class LocalPathInput(UserInput, declared_name=None):
    path: str

    @property
    def display(self) -> str:
        return f'{self.label}: {self.path}'


class ImageInput(UserInput, declared_name='image'):
    label = 'Image'


class LocalImageInput(LocalPathInput, declared_name='localImage'):
    label = 'Image'


class AudioInput(UserInput, declared_name='audio'):
    url: str
    label = 'Audio'


class LocalAudioInput(LocalPathInput, declared_name='localAudio'):
    label = 'Audio'


class SkillInput(UserInput, declared_name='skill'):
    name: str
    path: str

    @property
    def display(self) -> str:
        return f'Skill: {self.name}'


class MentionInput(UserInput, declared_name='mention'):
    name: str
    path: str

    @property
    def display(self) -> str:
        return f'@{self.name}'




class RequestParams(WireModel):
    method: ClassVar[str]


class ReadRateLimits(RequestParams):
    method = 'account/rateLimits/read'


class RateLimitsResponse(WireModel):
    rate_limits: RateLimits = Field(alias='rateLimits')


class InterruptTurn(RequestParams):
    method = 'turn/interrupt'
    threadId: str
    turnId: str


class LatestTurn(RequestParams):
    method = 'thread/turns/list'
    threadId: str
    limit: int = 1
    sortDirection: Literal['desc'] = 'desc'


class TurnInput(RequestParams):
    method = 'turn/start'
    threadId: str
    clientUserMessageId: str


class MessageInput(TurnInput):
    input: tuple[TextInput, ...] = Field(min_length=1)


class ClientId(DeclaredFamily):
    """Codex's optional wire key is decoded once, before item behavior is selected."""

    @classmethod
    @boundary_decoder
    def decode(cls, value: str | None) -> ClientId:
        if value is None:
            return NoClientId()
        if value.startswith(BusClientId.prefix):
            return BusClientId(FieldCodec.decode(MessageId, value[len(BusClientId.prefix):]))
        return ForeignClientId(value)

    def completed(self, item: UserItem, turn_id: NativeTurnId,
                  events: tuple[TranscriptEvent, ...]) -> RuntimeUpdate:
        return CompletedItem(turn_id, item.id, events)


@dataclass(frozen=True)
class NoClientId(ClientId):
    pass


@dataclass(frozen=True)
class ForeignClientId(ClientId):
    text: str


@dataclass(frozen=True)
class BusClientId(ClientId):
    message_id: MessageId
    prefix: ClassVar[str] = 'comms:'

    @property
    def external(self) -> str:
        return self.prefix + self.message_id

    def completed(self, item: UserItem, turn_id: NativeTurnId,
                  events: tuple[TranscriptEvent, ...]) -> RuntimeUpdate:
        return BridgeInputObserved(
            events, self.message_id, item.input_text,
            ObservedBridgeInput(turn_id, item.id, events[0].timestamp),
            source_turn=NamedSourceTurn(turn_id),
        )


class BusInput(MessageInput):
    @classmethod
    def for_message(cls, thread: str, message_id: MessageId, text: str) -> BusInput:
        return cls(threadId=thread, clientUserMessageId=BusClientId(message_id).external,
                   input=(TextInput(text=text),))


SEND_TOOL = 'comms_send'


class ToolOutput(WireModel):
    name: Literal[SEND_TOOL] = SEND_TOOL
    output: str


class DisplayOutput(TurnInput):
    input: tuple[()] = ()
    toolOutput: ToolOutput


class ClientInfo(WireModel):
    name: str = 'agent_comms_push'
    version: str = '2'


class Capabilities(WireModel):
    experimentalApi: bool = True
    optOutNotificationMethods: tuple[str, ...] = ()


class Initialize(RequestParams):
    method = 'initialize'
    clientInfo: ClientInfo = Field(default_factory=ClientInfo)
    capabilities: Capabilities = Field(default_factory=Capabilities)


class InitializeResponse(WireModel):
    userAgent: str


class ResumeThread(RequestParams):
    method = 'thread/resume'
    threadId: str
    excludeTurns: bool = True


class ThreadStatus(TaggedWire, affix=""):
    """What Codex says its thread is doing; the bridge reports it on attaching."""

    def update(self) -> RuntimeUpdate:
        return TurnEnded()

    async def attached(self, active: Callable[[], Awaitable[RuntimeUpdate]]) -> RuntimeUpdate:
        return self.update()


class NotLoadedStatus(ThreadStatus, declared_name='notLoaded'):
    pass


class IdleStatus(ThreadStatus, declared_name='idle'):
    pass


class SystemErrorStatus(ThreadStatus, declared_name='systemError'):
    pass


class ActiveStatus(ThreadStatus, declared_name='active'):

    def update(self) -> RuntimeUpdate:
        return TurnStarted()

    async def attached(self, active: Callable[[], Awaitable[RuntimeUpdate]]) -> RuntimeUpdate:
        return await active()


class ResumedThreadState(WireModel):
    status: Declared[ThreadStatus]
    cwd: str = ''


class ResumedThread(WireModel):
    thread: ResumedThreadState


Params = TypeVar('Params', bound=RequestParams)


class Request(WireModel, Generic[Params]):
    id: int
    method: str
    params: SerializeAsAny[Params]


class Initialized(WireModel):
    method: Literal['initialized'] = 'initialized'


class CodexRefused(RuntimeError):
    """The server answered a request with a JSON-RPC error. That alone does not prove the request
    had no effect; only a specific refusal (``CodexDraining``) says so."""


class CodexDraining(CodexRefused):
    """The server is shutting down and asks for the same request again after reconnecting."""


class RpcError(WireModel):
    code: int
    message: str
    data: JsonValue = None

    def refusal(self) -> CodexRefused:
        # Codex gives draining no error code of its own; its message is the only signal on the wire.
        refused = CodexDraining if self.message.startswith('Server is draining') else CodexRefused
        return refused(f'Codex: {self.message}')




class RpcReplyTarget(ABC):
    """Match replies and retain what Codex sends unasked on their existing connection."""

    pending: deque[RpcIncoming]

    @abstractmethod
    def answer(self, request_id: int) -> Future[JsonValue]: ...


class RpcReply(WireModel, ABC):
    @abstractmethod
    def route(self, connection: RpcReplyTarget) -> None: ...


class RpcSuccess(RpcReply):
    id: int
    result: JsonValue

    def route(self, connection: RpcReplyTarget) -> None:
        connection.answer(self.id).set_result(self.result)


class RpcFailure(RpcReply):
    error: RpcError


class RpcRequestFailure(RpcFailure):
    id: int

    def route(self, connection: RpcReplyTarget) -> None:
        connection.answer(self.id).set_exception(self.error.refusal())


class RpcConnectionFailure(RpcFailure):
    id: None

    def route(self, connection: RpcReplyTarget) -> None:
        raise ConnectionError('Codex reported a failure outside any request')


class RpcIncoming(RpcReply):
    """What Codex sends unasked, kept in order for the stream that reads it."""

    method: str
    params: JsonValue

    def route(self, connection: RpcReplyTarget) -> None:
        connection.pending.append(self)

    @abstractmethod
    def received(self, stream: ItemStream) -> RuntimeUpdate | None: ...


class RpcNotification(RpcIncoming):
    def received(self, stream: ItemStream) -> RuntimeUpdate | None:
        return stream.receive(self)


class RpcServerRequest(RpcIncoming):
    """A request Codex sends this client and waits on: an approval, or a question for the
    person. Without an id of its own it would pass for a notification nobody answers."""

    id: int | str

    def received(self, stream: ItemStream) -> RuntimeUpdate | None:
        stream.requested(self)
        return None


RPC_RESPONSE = WireModel.adapter(
    RpcSuccess | RpcRequestFailure | RpcConnectionFailure | RpcServerRequest | RpcNotification)


class CodexReply(ABC):
    """What the bridge answers one of Codex's requests with, or nothing."""

    @abstractmethod
    def sent(self) -> str | None:
        """The JSON-RPC response to send; None leaves the request to Codex's own prompt."""


class NoCodexReply(CodexReply):
    def sent(self) -> None:
        return None


@dataclass(frozen=True)
class CodexResult(CodexReply):
    request: int | str
    result: JsonValue

    def sent(self) -> str:
        # Codex's app-server neither sends nor expects a "jsonrpc" field.
        return json.dumps({'id': self.request, 'result': self.result})


class CodexAsk(DeclaredWireFamily, WireModel, AsksPerson[CodexReply], affix=""):
    """One of Codex's requests to the person, named by its JSON-RPC method. Its id comes
    from the request around these params."""

    requestId: int | str
    threadId: str
    turnId: str
    itemId: str

    @property
    def key(self) -> int | str:
        return self.requestId

    def cancelled(self) -> CodexReply:
        return NoCodexReply()

    def result(self, result: JsonValue) -> CodexReply:
        return CodexResult(self.requestId, result)


class CodexApproval(CodexAsk, OnceOrReject[CodexReply], declared_name=None):
    """Approved for this one action, or declined so the turn goes on without it; never
    accepted for the session."""

    reason: str | None = None

    def allowed(self) -> CodexReply:
        return self.result({'decision': 'accept'})

    def rejected(self) -> CodexReply:
        return self.result({'decision': 'decline'})


class CommandApproval(CodexApproval, declared_name='item/commandExecution/requestApproval'):
    kind: ClassVar[str] = 'codex.command'
    command: str | None = None
    cwd: str | None = None

    @property
    def title(self) -> str:
        return f'Codex: run {self.command}' if self.command else 'Codex: run a command'

    @property
    def body(self) -> str:
        return json.dumps({'command': self.command, 'cwd': self.cwd, 'reason': self.reason},
                          indent=2, ensure_ascii=False)


class FileChangeApproval(CodexApproval, declared_name='item/fileChange/requestApproval'):
    kind: ClassVar[str] = 'codex.file_change'
    grantRoot: str | None = None

    @property
    def title(self) -> str:
        return 'Codex: change files'

    @property
    def body(self) -> str:
        return json.dumps({'reason': self.reason, 'grantRoot': self.grantRoot},
                          indent=2, ensure_ascii=False)


class AskedOption(WireModel):
    label: str
    description: str = ''


class AskedInput(WireModel):
    id: str
    question: str
    header: str = ''
    options: list[AskedOption] | None = None

    def field(self) -> FormField:
        """A choice among its options, or written text when it offers none."""
        options = self.options or ()
        if options:
            return ChoiceField(name=self.id, title=self.question, options=tuple(o.label for o in options))
        return TextField(name=self.id, title=self.question)


class InputRequest(CodexAsk, declared_name='item/tool/requestUserInput'):
    """Codex's question tool: one form field per question, answered under its id."""

    kind: ClassVar[str] = 'codex.question'
    questions: list[AskedInput]

    def question(self) -> Question:
        return FormQuestion(message='Codex is asking', fields=tuple(item.field() for item in self.questions))

    def filled(self, content: dict[str, JsonValue]) -> CodexReply:
        return self.result({'answers': {
            item.id: {'answers': [str(content[item.id])] if item.id in content else []}
            for item in self.questions}})


class Item(TaggedWire, affix=""):
    wire_tag: ClassVar[str]

    @classmethod
    def tag(cls) -> str:
        return cls.wire_tag

    id: NativeItemId
    # What the CLI is doing while it produces this item.
    doing: ClassVar[str] = ''

    @abstractmethod
    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        """The finished item's presentation at its source record's time."""

    def completed(
        self, turn_id: NativeTurnId, events: tuple[TranscriptEvent, ...]
    ) -> RuntimeUpdate:
        return CompletedItem(turn_id, self.id, events)

    def accumulator(self, started_at: EventTime) -> DraftAccumulator:
        return DraftAccumulator(started_at)

    def import_to(self, entry: ItemEntry, history: ImportSink) -> None:
        """Partial generated output is not part of the saved conversation."""
        if entry.completed:
            entry.publication().add_to(history)

    def notice(self, text: str, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return (NoticeTranscript(text, position=self.id, timestamp=timestamp),)

    @property
    def phase(self) -> TurnPhase:
        return ModelWaitPhase(self.doing)


class ToolCallItem(WireModel):
    """An item whose wire id is also its tool call's identity, typed once at decode."""

    call_id: ToolCallId = Field(validation_alias='id', exclude=True)


class AccumulatedItem(Item):
    @abstractmethod
    def accumulator(self, started_at: EventTime) -> PresentableDraft: ...

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.accumulator(EventTime.capture(timestamp)).events


class NoTranscript:
    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return ()


class TextBody(WireModel):
    text: str

    def accumulator(self, started_at: EventTime) -> TextDraft:
        return TextDraft.from_parts(AssistantTranscript, (self.text,), started_at, self.id)


class AssistantItem(TextBody, AccumulatedItem):
    wire_tag = 'agentMessage'
    doing = 'Replying'


class PlanItem(TextBody, AccumulatedItem):
    wire_tag = 'plan'
    doing = 'Planning'


class ReasoningItem(AccumulatedItem):
    wire_tag = 'reasoning'
    summary: list[str] = Field(default_factory=list)

    def accumulator(self, started_at: EventTime) -> ParagraphDraft:
        # Only public summaries; private/raw reasoning is never projected.
        return ParagraphDraft.from_parts(ThinkingTranscript, self.summary, started_at, self.id)


class UserItem(Item):
    wire_tag = 'userMessage'
    content: list[Declared[UserInput]]
    clientId: Annotated[
        ClientId, ValidateAs(str | None, ClientId.decode),
    ] = Field(default_factory=NoClientId)

    @property
    def input_text(self) -> str:
        return '\n'.join(part.display for part in self.content)

    def import_to(self, entry: ItemEntry, history: ImportSink) -> None:
        """An accepted user input stays context while its generated turn is still running."""
        history.append(ImportedRequest(self.input_text))

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return (UserTranscript(self.input_text, position=self.id, timestamp=timestamp),)

    def completed(
        self, turn_id: NativeTurnId, events: tuple[TranscriptEvent, ...]
    ) -> RuntimeUpdate:
        return self.clientId.completed(self, turn_id, events)


class ToolItem(ToolCallItem, Item):
    def accumulator(self, started_at: EventTime) -> ToolDraft:
        return ToolDraft(started_at, (self.call.started(self.id, started_at.recorded_at('Codex tool start')),))

    @property
    @abstractmethod
    def tool_name(self) -> str: ...

    @property
    @abstractmethod
    def arguments(self) -> dict[str, JsonValue]: ...

    @property
    @abstractmethod
    def output(self) -> str: ...

    @property
    @abstractmethod
    def succeeded(self) -> bool: ...

    @property
    def call(self) -> ToolCall:
        shown = ToolCall(self.call_id, self.tool_name, self.arguments)
        return ToolDeclaration.record(
            self.tool_name, self.arguments, call_id=self.call_id
        ).recorded_call(shown)

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.call.finished(self.output, self.succeeded, self.id, timestamp)

    @property
    def phase(self) -> TurnPhase:
        call = self.call
        return ToolRunningPhase(tools=((call.id, call.title),))


class CommandItem(ToolItem):
    wire_tag = 'commandExecution'
    command: str
    status: str
    aggregatedOutput: str | None = None
    exitCode: int | None = None

    @property
    def tool_name(self) -> str:
        return 'bash'  # Core's declared shell tool, which presents its command

    @property
    def arguments(self) -> dict[str, JsonValue]:
        return {'command': self.command}

    @property
    def output(self) -> str:
        return self.aggregatedOutput or ''

    @property
    def succeeded(self) -> bool:
        return self.status == 'completed' and self.exitCode == 0


class ToolContentPart(TaggedWire, affix=""):

    @property
    @abstractmethod
    def display(self) -> str: ...


class ToolText(TextDisplay, ToolContentPart, declared_name='inputText'):
    pass


class ToolImage(ToolContentPart, declared_name='inputImage'):
    imageUrl: str

    @property
    def display(self) -> str:
        return '[Image output]'


class ToolAudio(ToolContentPart, declared_name='inputAudio'):
    audioUrl: str

    @property
    def display(self) -> str:
        return '[Audio output]'




class ToolInput(WireModel):
    input_value: dict[str, JsonValue] = Field(alias='arguments')

    @property
    def arguments(self) -> dict[str, JsonValue]:
        return self.input_value


class DynamicToolItem(ToolInput, ToolItem):
    wire_tag = 'dynamicToolCall'
    tool: str
    contentItems: list[Declared[ToolContentPart]] = Field(default_factory=list)
    success: bool | None = None

    @field_validator('contentItems', mode='before')
    @classmethod
    @boundary_decoder
    def no_content(cls, value: list[JsonValue] | None) -> list[JsonValue]:
        # The app server sends null for a call that has no content items.
        return [] if value is None else value

    @property
    def tool_name(self) -> str:
        return self.tool

    @property
    def output(self) -> str:
        return '\n'.join(part.display for part in self.contentItems)

    @property
    def succeeded(self) -> bool:
        if self.success is None:
            raise ValueError('Completed dynamic tool has no success result')
        return self.success


class McpResult(WireModel):
    # App-server explicitly declares each MCP result content as arbitrary JSON.
    # Preserve that external value instead of inventing nullable content fields.
    content: list[JsonValue]
    structuredContent: JsonValue = None
    isError: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.isError


class McpError(WireModel):
    message: str


class McpToolItem(ToolInput, ToolItem):
    wire_tag = 'mcpToolCall'
    server: str
    tool: str
    status: str
    result: McpResult | None = None
    error: McpError | None = None

    @property
    def tool_name(self) -> str:
        return f'{self.server}/{self.tool}'

    @property
    def output(self) -> str:
        if self.error is not None:
            return self.error.message
        if self.result is None:
            return ''
        return json.dumps(self.result.content, ensure_ascii=False)

    @property
    def succeeded(self) -> bool:
        if self.status == 'inProgress':
            raise ValueError('MCP tool completed notification still says inProgress')
        return self.status == 'completed' and self.error is None and (
            self.result is None or self.result.succeeded)


class FunctionOutputItem(ToolCallItem, Item):
    wire_tag = 'functionCallOutput'
    name: str
    output: str

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return (ToolEndTranscript(
            position=self.id, timestamp=timestamp, tool_call_id=self.call_id,
            tool_name=self.name, text=self.output),)


class SendOutputItem(NoTranscript, FunctionOutputItem):
    # The bridge's send result is already rendered from the bus in Toad.
    name: Literal[SEND_TOOL]


class CompactionItem(Item):
    wire_tag = 'contextCompaction'

    @property
    def phase(self) -> TurnPhase:
        return CompactionPhase()

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice('Context compacted.', timestamp)

    def completed(
        self, turn_id: NativeTurnId, events: tuple[TranscriptEvent, ...],
    ) -> RuntimeUpdate:
        return ContextReplacedItem(turn_id, self.id, events)


class HookPromptItem(NoTranscript, Item):
    # Harness instructions are not assistant output.
    wire_tag = 'hookPrompt'


class ReviewBody(WireModel):
    review: str

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice(self.review, timestamp)


class EnteredReviewItem(ReviewBody, Item):
    wire_tag = 'enteredReviewMode'


class ExitedReviewItem(ReviewBody, Item):
    wire_tag = 'exitedReviewMode'


class SleepItem(ToolCallItem, Item):
    wire_tag = 'sleep'
    durationMs: int

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice(f'Waited ({self.durationMs} ms requested).', timestamp)

    @property
    def phase(self) -> TurnPhase:
        return ToolRunningPhase(tools=((self.call_id, f'Waiting {self.durationMs} ms'),))


class ImageViewItem(Item):
    wire_tag = 'imageView'
    path: str

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice(f'Image: {self.path}', timestamp)


class ImageGenerationItem(Item):
    wire_tag = 'imageGeneration'
    status: str
    result: str
    savedPath: str | None = None

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice(
            f'Image generation: {self.status}' + (f' — {self.savedPath}' if self.savedPath else ''),
            timestamp,
        )


class WebSearchItem(ToolCallItem, Item):
    wire_tag = 'webSearch'
    query: str
    action: JsonValue = None
    results: JsonValue = None

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        # Search status carries no success flag. Do not invent a successful end.
        return self.notice(f'Web search: {self.query}', timestamp)

    @property
    def phase(self) -> TurnPhase:
        return ToolRunningPhase(tools=((self.call_id, f'Searching: {self.query}'),))


class PatchChange(TaggedWire, affix=""):

    @abstractmethod
    def patch(self, path: str, content: str) -> ToolDiff | NoToolDiff: ...


class AddedFile(PatchChange, declared_name='add'):

    def patch(self, path: str, content: str) -> ToolDiff | NoToolDiff:
        return ToolDiff.between('/dev/null', path, '', content)


class DeletedFile(PatchChange, declared_name='delete'):

    def patch(self, path: str, content: str) -> ToolDiff | NoToolDiff:
        return ToolDiff.between(path, '/dev/null', content, '')


class UpdatedFile(PatchChange, declared_name='update'):
    move_path: str | None = None

    def patch(self, path: str, content: str) -> ToolDiff:
        before, after = path, path if self.move_path is None else self.move_path
        if self.move_path is not None:
            # Codex appends the destination outside its unified hunk text.
            content = content.removesuffix(f'\n\nMoved to: {self.move_path}')
        return ToolDiff(f'--- {before}\n+++ {after}\n{content}')


class FileChange(WireModel):
    path: str
    diff: str
    kind: Declared[PatchChange]

    def call(self, call_id: ToolCallId) -> DecodedToolCall:
        return ToolCall(call_id, 'edit', {'path': self.path}).recorded(
            FilePatchTool(path=self.path))

    def events(
        self, item_id: NativeItemId, call_id: ToolCallId, ok: bool, timestamp: float,
    ) -> tuple[TranscriptEvent, ...]:
        call = self.call(call_id)
        diff = self.kind.patch(self.path, self.diff)
        return diff.patch(call).finished('', ok, item_id, timestamp)


class FileChangeItem(ToolCallItem, Item):
    wire_tag = 'fileChange'
    doing = 'Editing files'
    changes: list[FileChange]
    status: Literal['inProgress', 'completed', 'failed', 'declined']

    def accumulator(self, started_at: EventTime) -> ToolDraft:
        timestamp = started_at.recorded_at('Codex file change start')
        return ToolDraft(started_at, tuple(
            change.call(self.change_call(index)).started(self.change_item(index), timestamp)
            for index, change in enumerate(self.changes)))

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        if self.status == 'inProgress':
            raise ValueError('File change completion still says inProgress')
        return tuple(event for index, change in enumerate(self.changes)
                     for event in change.events(
                         self.change_item(index), self.change_call(index),
                         self.status == 'completed', timestamp))

    # Codex reports one item for several changes; each change is its own item and call.
    def change_item(self, index: int) -> NativeItemId:
        return NativeItemId(f'{self.id}:{index}')

    def change_call(self, index: int) -> ToolCallId:
        return ToolCallId(f'{self.call_id}:{index}')


class AgentState(WireModel):
    status: str
    message: str | None = None


class AgentToolItem(Item):
    wire_tag = 'collabAgentToolCall'
    tool: str
    status: str
    receiverThreadIds: list[str]
    agentsStates: dict[str, AgentState]

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice(
            f'{self.tool}: {self.status}\n' + '\n'.join(
                f'{name}: {state.status}' + (f' — {state.message}' if state.message else '')
                for name, state in self.agentsStates.items()
            ),
            timestamp,
        )


class AgentActivityItem(Item):
    wire_tag = 'subAgentActivity'
    agentPath: str
    agentThreadId: str
    kind: str

    def events(self, timestamp: float) -> tuple[TranscriptEvent, ...]:
        return self.notice(f'{self.agentPath}: {self.kind}', timestamp)


# The existing registration owner derives this wire grammar from declarations.
# A new item supplies its tag and behavior once, without a second decoder edit.


class ItemsList(RequestParams):
    method = 'thread/items/list'
    threadId: str
    limit: int = 20
    sortDirection: Literal['desc'] = 'desc'
    cursor: str | None = None


class TurnScopedItem(WireModel):
    """A Codex item record carrying a decoded native turn identifier."""

    turnId: str

    @property
    def turn(self) -> NativeTurnId:
        return FieldCodec.decode(NativeTurnId, self.turnId)


class ItemEntry(TurnScopedItem):
    item: Declared[Item]
    completedAtMs: int | None = None

    @staticmethod
    def _decode_start(milliseconds: int | None) -> EventTime:
        return (
            UnrecordedEventTime() if milliseconds is None
            else EventTime.capture(milliseconds / 1000)
        )

    started_at: Annotated[EventTime, ValidateAs(int | None, _decode_start)] = Field(
        alias='startedAtMs', default_factory=UnrecordedEventTime,
    )

    @property
    def completed(self) -> bool:
        return self.completedAtMs is not None

    def publication(self) -> RuntimeUpdate:
        if self.completedAtMs is None:
            raise ValueError(f'Item {self.item.id} has not finished')
        event_time = self.started_at.continued_from(self.completedAtMs / 1000)
        return self.item.completed(
            self.turn, self.item.events(event_time.recorded_at('A Codex item')))


class ItemsPage(WireModel):
    data: list[ItemEntry]
    nextCursor: str | None = None

    def import_to(self, history: ImportSink) -> None:
        for entry in reversed(self.data):
            entry.item.import_to(entry, history)

    def publication(self) -> PublishedPage:
        # Codex's nullable wire value is decoded here; no reader interprets it.
        match self.nextCursor:
            case str() as cursor:
                earlier = EarlierPage(cursor)
            case None:
                earlier = NoEarlierPage()
        return PublishedPage(tuple(PageItem(entry.turn, entry.item.id, entry.publication())
                                   for entry in reversed(self.data) if entry.completed), earlier)


class TranscriptNotification(DeclaredWireFamily, WireModel, ABC, affix=""):
    threadId: str

    @abstractmethod
    def apply(self, stream: ItemStream) -> RuntimeUpdate | None: ...


class RequestResolved(TranscriptNotification, declared_name='serverRequest/resolved'):
    """Codex settled one of its requests, answered by another client or ended with its
    turn: nothing is asked of the person any more."""

    requestId: int | str

    def apply(self, stream: ItemStream) -> None:
        stream.questions.withdraw(self.requestId)


class TurnHeader(WireModel):
    id: str

    @property
    def turn_id(self) -> NativeTurnId:
        return FieldCodec.decode(NativeTurnId, self.id)


class TurnError(WireModel):
    message: str


class ListedTurn(TurnHeader):
    status: Literal['inProgress', 'completed', 'interrupted', 'failed']

    def update(self, stream: ItemStream) -> RuntimeUpdate:
        if self.status == 'inProgress':
            return stream.turn_started(self.turn_id)
        return TurnEnded()


class LatestTurnPage(WireModel):
    data: list[ListedTurn] = Field(max_length=1)

    def update(self, stream: ItemStream) -> RuntimeUpdate:
        # A turn can finish between thread/resume and the bounded snapshot.
        return next((turn.update(stream) for turn in self.data), TurnEnded())


class CompletedTurnHeader(TurnHeader):
    error: TurnError | None = None

    def finished(self) -> RuntimeUpdate:
        if self.error is None:
            return FinishedTurn(self.turn_id)
        return FailedTurn(self.turn_id, CodelessProviderDiagnosticError(self.error.message), time.time())


class TurnBegan(TranscriptNotification, declared_name='turn/started'):
    turn: TurnHeader

    def apply(self, stream: ItemStream) -> RuntimeUpdate:
        return stream.turn_started(self.turn.turn_id)


class TurnFinished(TranscriptNotification, declared_name='turn/completed'):
    turn: CompletedTurnHeader

    def apply(self, stream: ItemStream) -> RuntimeUpdate:
        return self.turn.finished()


class ItemNotification(TurnScopedItem, TranscriptNotification):
    pass


class Started(ItemNotification, declared_name='item/started'):
    item: Declared[Item]
    startedAtMs: int

    def apply(self, stream: ItemStream) -> RuntimeUpdate:
        return StartedItem(self.turn, self.item.id, self.item.phase,
                           self.item.accumulator(EventTime.capture(self.startedAtMs / 1000)))


class Completed(ItemNotification, declared_name='item/completed'):
    item: Declared[Item]
    completedAtMs: int

    def apply(self, stream: ItemStream) -> RuntimeUpdate:
        # Completion is authoritative, including after joining mid-item.
        return ItemEntry(turnId=self.turnId, item=self.item,
                         completedAtMs=self.completedAtMs).publication()


class TextDelta(ItemNotification, declared_name=None):
    item_id: NativeItemId = Field(alias='itemId')
    delta: str
    def section(self) -> int:
        return 0

    def apply(self, stream: ItemStream) -> AppendDraftItem:
        return AppendDraftItem(self.turn, self.item_id, self.delta, self.section())


class AssistantDelta(TextDelta, declared_name='item/agentMessage/delta'):
    pass


class ReasoningDelta(TextDelta, declared_name='item/reasoning/summaryTextDelta'):
    summaryIndex: int = Field(ge=0)

    def section(self) -> int:
        return self.summaryIndex


class ItemStream:
    """Decode this thread's parts; the shared output owns their accumulation. Its requests
    to the person go to `questions`."""

    def __init__(self, thread: str, questions: HarnessQuestions[CodexReply] = IgnoredQuestions()):
        self.thread = thread
        self.questions = questions

    async def attached(self, status: ThreadStatus) -> RuntimeUpdate:
        return status.update()

    def turn_started(self, turn_id: NativeTurnId) -> TurnStarted:
        """Decoding history alone grants no control of the live session."""
        return TurnStarted()

    def requested(self, request: RpcServerRequest) -> None:
        """Codex asks this thread's person only through the requests it declares; any other
        is left for a client that answers it (the TUI refreshes its own auth, say)."""
        try:
            declaration = CodexAsk.member_named(request.method)
        except UnknownFamilyMember:
            return
        ask = declaration.model_validate({**cast(dict, request.params), 'requestId': request.id})
        if ask.threadId == self.thread:
            self.questions.ask(ask)

    def receive(self, notification: RpcNotification) -> RuntimeUpdate | None:
        try:
            declaration = TranscriptNotification.member_named(notification.method)
        except UnknownFamilyMember:
            return None
        event = declaration.model_validate(notification.params)
        if event.threadId != self.thread:
            return None
        return event.apply(self)
