"""OpenCode's session events drive both input confirmation and live output."""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from itertools import takewhile
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal
from urllib.parse import quote

from pydantic import Field, JsonValue

from agent_comms.cli_bridges.cli_protocol import Declared, TaggedWire
from agent_comms.cli_bridges.opencode_parts import MessageInfo, Part, SavedMessage, UserMessage
from agent_comms.cli_bridges.runtime_updates import (
    AllTurnsEnded,
    AppendDraftItem,
    RuntimeUpdate,
    TurnEnded,
    TurnStarted,
)
from agent_comms.cli_bridges.wire_models import DeclaredWireFamily, WireModel
from agent_comms.execution.questions import (
    AllowOnceOption,
    ChoiceField,
    ChoiceRequest,
    FormField,
    FormQuestion,
    MultiChoiceField,
    PermissionOptionId,
    PermissionQuestion,
    Question,
    QuestionOption,
    RejectOnceOption,
)
from agent_comms.transport.asked_questions import AskingCall
from agent_comms.execution.turn_item import NativeItemId, NativeTurnId
from agent_comms.nominal.declared_family import UnknownFamilyMember
from agent_comms.nominal.field_codec import FieldCodec

if TYPE_CHECKING:
    from agent_comms.cli_bridges.opencode import OpenCodeConnection


class TextInput(WireModel):
    type: Literal['text'] = 'text'
    text: str


class Prompt(WireModel):
    parts: tuple[TextInput, ...]


class Toast(WireModel):
    message: str
    variant: Literal['info', 'success', 'warning', 'error']
    title: str = 'Comms'


class Revert(WireModel):
    """The message a user reverted to; it and everything after it were undone. A session
    nobody reverted undid nothing."""
    messageID: str = ''

    def kept(self, messages: Iterable[SavedMessage]) -> Iterator[SavedMessage]:
        return takewhile(lambda saved: saved.info.id != self.messageID, messages)


class Session(WireModel):
    id: str
    directory: str
    title: str | None = None
    revert: Revert = Field(default_factory=Revert)


class SavedInput(WireModel):
    info: UserMessage


class PartUpdate(WireModel):
    sessionID: str
    part: Declared[Part]


class PartDelta(WireModel):
    sessionID: str
    messageID: str
    part_id: NativeItemId = Field(alias='partID')
    field: Literal['text']
    delta: str

    @property
    def turn(self) -> NativeTurnId:
        return FieldCodec.decode(NativeTurnId, self.messageID)


class NativeError(WireModel):
    name: str
    data: JsonValue


class SessionError(WireModel):
    sessionID: str | None = None
    error: NativeError | None = None


class SessionStatus(TaggedWire, affix=""):

    @abstractmethod
    def publication(self) -> RuntimeUpdate: ...

    def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        return (self.publication(),)


class IdleStatus(SessionStatus, declared_name='idle'):

    def publication(self) -> RuntimeUpdate:
        return TurnEnded()

    def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        # All preceding parts have passed through this ordered subscription.
        stream.messages.clear()
        return (AllTurnsEnded(),)


class BusyStatus(SessionStatus, declared_name='busy'):

    def publication(self) -> RuntimeUpdate:
        return TurnStarted()


class RetryStatus(SessionStatus, declared_name='retry'):
    attempt: int
    message: str
    next: int | float

    def publication(self) -> RuntimeUpdate:
        return TurnStarted(f'Retry {self.attempt}: {self.message}')


SESSION_STATUSES = WireModel.adapter(dict[str, Declared[SessionStatus]])
MESSAGES = WireModel.adapter(list[SavedMessage])


class StatusUpdate(WireModel):
    sessionID: str
    status: Declared[SessionStatus]


class MessageUpdate(WireModel):
    info: Declared[MessageInfo]


class OpenCodeReply(ABC):
    """What the bridge posts back for one of OpenCode's requests, or nothing."""

    @abstractmethod
    def posted(self) -> tuple[str, JsonValue] | None:
        """The path and JSON body to post; None leaves the request to OpenCode's own prompt."""


class NoReply(OpenCodeReply):
    def posted(self) -> None:
        return None


@dataclass(frozen=True)
class PermissionReply(OpenCodeReply):
    request: str
    reply: Literal['once', 'reject']

    def posted(self) -> tuple[str, JsonValue]:
        return f'/permission/{quote(self.request, safe="")}/reply', {'reply': self.reply}


@dataclass(frozen=True)
class QuestionReply(OpenCodeReply):
    request: str
    answers: tuple[tuple[str, ...], ...]

    def posted(self) -> tuple[str, JsonValue]:
        return (f'/question/{quote(self.request, safe="")}/reply',
                {'answers': [list(labels) for labels in self.answers]})


class OpenCodeAsk(WireModel, ChoiceRequest[OpenCodeReply]):
    """One request OpenCode puts to the person: the bus asks it, and the person's answer is
    posted back. Nothing answered posts nothing."""

    id: str
    sessionID: str
    kind: ClassVar[str]

    def call(self) -> AskingCall:
        return AskingCall(tool=self.kind, tool_input={'requestID': self.id})

    @abstractmethod
    def question(self) -> Question: ...

    def choice(self, option_id: PermissionOptionId) -> OpenCodeReply:
        return NoReply()

    def cancelled(self) -> OpenCodeReply:
        return NoReply()


class PermissionAsk(OpenCodeAsk):
    """May OpenCode use this permission on these patterns? Allow once or reject; never always."""

    kind: ClassVar[str] = 'opencode.permission'
    allow: ClassVar[PermissionOptionId] = PermissionOptionId('allow-once')
    reject: ClassVar[PermissionOptionId] = PermissionOptionId('reject')
    permission: str
    patterns: tuple[str, ...]
    metadata: dict[str, JsonValue]

    def question(self) -> Question:
        return PermissionQuestion(
            title=f'OpenCode: {self.permission}',
            body=json.dumps({'patterns': list(self.patterns), 'metadata': self.metadata},
                            indent=2, ensure_ascii=False),
            call_id=self.id,
            options=(QuestionOption(id=self.allow, label='Allow once', kind=AllowOnceOption()),
                     QuestionOption(id=self.reject, label='Reject', kind=RejectOnceOption())),
        )

    def choice(self, option_id: PermissionOptionId) -> OpenCodeReply:
        return PermissionReply(self.id, 'once' if option_id == self.allow else 'reject')


class AskedChoice(WireModel):
    label: str


class AskedItem(WireModel):
    question: str
    header: str = ''
    options: tuple[AskedChoice, ...]
    multiple: bool = False

    def field(self, index: int) -> FormField:
        kind = MultiChoiceField if self.multiple else ChoiceField
        return kind(name=f'q{index}', title=self.question,
                    options=tuple(option.label for option in self.options))


class QuestionAsk(OpenCodeAsk):
    """OpenCode's question tool: one form field per question, answered in order."""

    kind: ClassVar[str] = 'opencode.question'
    questions: tuple[AskedItem, ...]

    def question(self) -> Question:
        return FormQuestion(message='OpenCode is asking',
                            fields=tuple(item.field(index) for index, item in enumerate(self.questions)))

    def filled(self, content: dict[str, JsonValue]) -> OpenCodeReply:
        return QuestionReply(self.id, tuple(
            self.labels(content.get(f'q{index}')) for index in range(len(self.questions))))

    @staticmethod
    def labels(value: JsonValue) -> tuple[str, ...]:
        """A single choice is one label, a multiple choice its labels."""
        match value:
            case list() as chosen:
                return tuple(str(label) for label in chosen)
            case str() as label:
                return (label,)
        return ()


class ReplyRecord(WireModel):
    sessionID: str
    requestID: str


class OpenCodeQuestions(ABC):
    """Who puts OpenCode's requests to the person for one event stream."""

    @abstractmethod
    def ask(self, request: OpenCodeAsk) -> None: ...

    @abstractmethod
    def withdraw(self, call: AskingCall) -> None:
        """Answered or rejected in OpenCode itself: nothing is asked any more."""


class IgnoredQuestions(OpenCodeQuestions):
    """A stream that only replays history puts nothing to anyone."""

    def ask(self, request: OpenCodeAsk) -> None: ...

    def withdraw(self, call: AskingCall) -> None: ...


class EventHeader(WireModel):
    type: str


class OpenCodeEvent(DeclaredWireFamily, WireModel, affix=""):
    async def saved_input(self, connection: OpenCodeConnection, text: str) -> UserMessage | None:
        return None

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        return ()

    @classmethod
    def decode(cls, payload: str) -> OpenCodeEvent:
        header = EventHeader.model_validate_json(payload)
        # The native bus also carries projects, files and sessions outside this
        # subscription. Only declared event kinds participate in this contract.
        try:
            declaration = cls.member_named(header.type)
        except UnknownFamilyMember:
            declaration = cls
        return declaration.model_validate_json(payload)


class Connected(OpenCodeEvent, declared_name='server.connected'):
    type: Literal['server.connected']


class PartUpdated(OpenCodeEvent, declared_name='message.part.updated'):
    properties: PartUpdate

    async def saved_input(self, connection: OpenCodeConnection, text: str) -> UserMessage | None:
        part = self.properties.part
        if self.properties.sessionID != connection.session or not part.matches(connection.session, text):
            return None
        return await connection.saved_input(part.messageID)

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        if self.properties.sessionID != stream.connection.session:
            return ()
        return await stream.part(self.properties.part)


class PartChanged(OpenCodeEvent, declared_name='message.part.delta'):
    properties: PartDelta

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        delta = self.properties
        if delta.sessionID != stream.connection.session:
            return ()
        return (AppendDraftItem(delta.turn, delta.part_id, delta.delta),)


class MessageUpdated(OpenCodeEvent, declared_name='message.updated'):
    properties: MessageUpdate

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        info = self.properties.info
        if info.sessionID != stream.connection.session:
            return ()
        stream.messages[info.id] = info
        return await info.time.snapshot_when_completed(info, stream)


class StatusChanged(OpenCodeEvent, declared_name='session.status'):
    properties: StatusUpdate

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        if self.properties.sessionID != stream.connection.session:
            return ()
        return self.properties.status.receive(stream)


class Failed(OpenCodeEvent, declared_name='session.error'):
    properties: SessionError

    async def saved_input(self, connection: OpenCodeConnection, text: str) -> UserMessage | None:
        if self.properties.sessionID in (None, connection.session):
            raise RuntimeError(f'OpenCode session error: {self.properties.model_dump_json()}')
        return None


class PermissionAsked(OpenCodeEvent, declared_name='permission.asked'):
    properties: PermissionAsk

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        if self.properties.sessionID == stream.connection.session:
            stream.questions.ask(self.properties)
        return ()


class QuestionAsked(OpenCodeEvent, declared_name='question.asked'):
    properties: QuestionAsk

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        if self.properties.sessionID == stream.connection.session:
            stream.questions.ask(self.properties)
        return ()


class RequestSettled(OpenCodeEvent, declared_name=None):
    """OpenCode settled one of its requests itself: the person answered in its own prompt."""

    kind: ClassVar[str]
    properties: ReplyRecord

    async def receive(self, stream: OpenCodeStream) -> tuple[RuntimeUpdate, ...]:
        if self.properties.sessionID == stream.connection.session:
            stream.questions.withdraw(AskingCall(tool=self.kind, tool_input={'requestID': self.properties.requestID}))
        return ()


class PermissionReplied(RequestSettled, declared_name='permission.replied'):
    kind: ClassVar[str] = PermissionAsk.kind


class QuestionReplied(RequestSettled, declared_name='question.replied'):
    kind: ClassVar[str] = QuestionAsk.kind


class QuestionRejected(RequestSettled, declared_name='question.rejected'):
    kind: ClassVar[str] = QuestionAsk.kind


class OpenCodeStream:
    """Decode message/part metadata; the shared output assembles live text."""

    def __init__(self, connection: OpenCodeConnection,
                 questions: OpenCodeQuestions = IgnoredQuestions()) -> None:
        self.connection = connection
        self.questions = questions
        self.messages: dict[str, MessageInfo] = {}

    def snapshot(self, saved: SavedMessage) -> tuple[RuntimeUpdate, ...]:
        self.know((saved,))
        return saved.publications()

    def know(self, saved: Iterable[SavedMessage]) -> None:
        """Parts that arrive later name only their message."""
        self.messages.update((message.info.id, message.info) for message in saved)

    async def part(self, part: Part) -> tuple[RuntimeUpdate, ...]:
        if part.messageID not in self.messages:
            saved = await self.connection.message(part.messageID)
            self.messages[saved.info.id] = saved.info
        info = self.messages[part.messageID]
        return info.present(part)
