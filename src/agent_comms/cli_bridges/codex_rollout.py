"""Codex's stored rollout: one JSON record per line, in the Responses item format.

The app-server (codex_protocol) reports the same conversation in a different item format; both
decoders produce the same transcript updates.
"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import BinaryIO

from agent_comms.cli_bridges.codex_provenance import CodexRolloutProvenance
from agent_comms.cli_bridges.history import CodexHistory, JsonLinesFile, OfflineHistory
from agent_comms.cli_bridges.runtime_updates import RuntimeUpdate, UnpublishedRuntimeUpdate
from agent_comms.nominal.field_codec import StoredSessionId
from agent_comms.nominal.text_digest import TextDigest
import json
from dataclasses import (
    field,
)
from typing import Annotated
from pydantic import (
    BeforeValidator,
    Field,
    JsonValue,
    TypeAdapter,
    field_validator,
    model_validator,
)
from agent_comms.cli_bridges.cli_protocol import (
    BeginsHistory,
    Declared,
    HistoryRecord,
    OpenWire,
    RequestTextWire,
    TimestampedWire,
    WireHeader,
)
from agent_comms.cli_bridges.codex_provenance import RolloutInstructionReader
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.cli_bridges.runtime_updates import HiddenItem
from agent_comms.cli_bridges.runtime_updates import HistoryNotice
from agent_comms.cli_bridges.runtime_updates import SessionFacts
from agent_comms.cli_bridges.runtime_updates import Summarized
from agent_comms.transport.tool_declaration import ToolDeclaration
from agent_comms.transcript.transcript_events import AssistantTranscript
from agent_comms.transcript.transcript_events import ToolEndTranscript
from agent_comms.transcript.transcript_events import ToolStartTranscript
from agent_comms.transcript.transcript_events import UserTranscript
from agent_comms.cli_bridges.wire_models import WireModel

@dataclass
class RolloutState:
    """Tool names by call id: a result names only its call."""
    tools: dict[ToolCallId, str] = field(default_factory=dict)
class ContentPart(WireModel):
    """Text parts carry `text`; images, audio and refusals carry none and add nothing."""
    text: str = ''
class RolloutItemHeader(WireHeader):
    @model_validator(mode='before')
    @classmethod
    def role(cls, value: dict) -> dict:
        # A message's role selects its member: the role is the item kind that matters.
        return {'type': '/'.join(part for part in (value.get('type'), value.get('role')) if part)}
class RolloutItem(OpenWire, RequestTextWire, affix=""):
    header = RolloutItemHeader

    def updates(self, state: RolloutState, position: int, timestamp: float) -> tuple[RuntimeUpdate, ...]:
        return ()

    def instructions(self) -> tuple[InstructionMessage, ...]:
        return ()
class ForeignItem(RolloutItem, declared_name='foreign'):
    """Reasoning, searches and other items that are not portable conversation."""
class MessageItem(RolloutItem, declared_name=None):
    content: list[ContentPart]

    @field_validator('content', mode='before')
    @classmethod
    def parts(cls, value: str | list) -> list:
        return [{'text': value}] if isinstance(value, str) else value

    @property
    def text(self) -> str:
        return '\n'.join(part.text for part in self.content if part.text)
class UserMessageItem(MessageItem, declared_name='message/user'):

    def updates(self, state: RolloutState, position: int, timestamp: float) -> tuple[RuntimeUpdate, ...]:
        return (HiddenItem((UserTranscript.at(self.text, position, timestamp),)),)

    def request(self) -> str:
        return self.text
class AssistantMessageItem(MessageItem, declared_name='message/assistant'):

    def updates(self, state: RolloutState, position: int, timestamp: float) -> tuple[RuntimeUpdate, ...]:
        return (HiddenItem((AssistantTranscript.at(self.text, position, timestamp),)),)
class InstructionMessage(MessageItem, declared_name=None):
    """Instructions the source session ran under: kept as references to their bytes, never as
    messages, because they were that session's instructions and are not this thread's."""

    def instructions(self) -> tuple[InstructionMessage, ...]:
        return (self,)
class SystemMessageItem(InstructionMessage, declared_name='message/system'):
    pass
class DeveloperMessageItem(InstructionMessage, declared_name='message/developer'):
    pass
class FunctionCallItem(RolloutItem, declared_name='function_call'):
    name: str
    call_id: ToolCallId
    arguments: str = ''

    @property
    def raw_input(self) -> dict[str, JsonValue]:
        return TypeAdapter(dict[str, JsonValue]).validate_json(self.arguments)

    def updates(self, state: RolloutState, position: int, timestamp: float) -> tuple[RuntimeUpdate, ...]:
        state.tools[self.call_id] = self.name
        return (HiddenItem((ToolStartTranscript(
            position=position, timestamp=timestamp, tool_call_id=self.call_id, tool_name=self.name, raw_input=self.raw_input,
            tool=ToolDeclaration.record(self.name, self.raw_input, call_id=self.call_id)),)),)
class CustomToolCallItem(FunctionCallItem, declared_name='custom_tool_call'):
    """A freeform tool (apply_patch): its input is text, not JSON arguments."""
    arguments: str = Field(default='', alias='input')

    @property
    def raw_input(self) -> dict[str, JsonValue]:
        return {'input': self.arguments}
def output_text(value: JsonValue) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
class FunctionCallOutputItem(RolloutItem, declared_name='function_call_output'):
    call_id: ToolCallId
    output: Annotated[str, BeforeValidator(output_text)] = ''

    def updates(self, state: RolloutState, position: int, timestamp: float) -> tuple[RuntimeUpdate, ...]:
        return (HiddenItem((ToolEndTranscript(
            position=position, timestamp=timestamp, tool_call_id=self.call_id,
            tool_name=state.tools.get(self.call_id, ''), text=self.output),)),)
class CustomToolCallOutputItem(FunctionCallOutputItem, declared_name='custom_tool_call_output'):
    pass
class RolloutRecord(TimestampedWire, OpenWire, HistoryRecord, affix=""):
    """One rollout line. Conversation is in the items a record carries; the record adds what
    it says about the session."""

    def entries(self) -> tuple[RolloutItem, ...]:
        return ()

    def own_updates(self) -> tuple[RuntimeUpdate, ...]:
        return ()

    def updates(self, state: RolloutState, position: int) -> tuple[RuntimeUpdate, ...]:
        return (*self.own_updates(), *(update for item in self.entries() for update in item.updates(state, position, self.timestamp)))

    def instructions(self) -> tuple[InstructionMessage, ...]:
        return tuple(instruction for item in self.entries() for instruction in item.instructions())

    def request(self) -> str:
        return next((text for item in reversed(self.entries()) if (text := item.request())), '')

    @property
    def session(self) -> SessionMeta:
        raise ValueError('A Codex rollout starts with its session metadata.')
class ForeignRecord(RolloutRecord, declared_name='foreign'):
    """Events the rollout mirrors from items (event_msg) and other bookkeeping."""
class SessionMeta(WireModel):
    id: str
    cwd: str = ''
class SessionMetaRecord(RolloutRecord, declared_name='session_meta'):
    payload: SessionMeta

    @property
    def session(self) -> SessionMeta:
        return self.payload

    def own_updates(self) -> tuple[RuntimeUpdate, ...]:
        return (SessionFacts(source_id=self.payload.id, project=self.payload.cwd),)
class TurnContext(WireModel):
    cwd: str = ''
class TurnContextRecord(RolloutRecord, declared_name='turn_context'):
    payload: TurnContext

    def own_updates(self) -> tuple[RuntimeUpdate, ...]:
        return (SessionFacts(project=self.payload.cwd),)
class Compaction(WireModel):
    message: str = ''
    summary: str = ''
    replacement_history: list[Declared[RolloutItem]] = Field(default_factory=list)
    guardian_history: list[JsonValue] = Field(default_factory=list)
class CompactedRecord(BeginsHistory, RolloutRecord, declared_name='compacted'):
    """Codex replaced the conversation with a summary and the items it kept."""
    payload: Compaction

    def entries(self) -> tuple[RolloutItem, ...]:
        return tuple(self.payload.replacement_history)

    def own_updates(self) -> tuple[RuntimeUpdate, ...]:
        private = (HistoryNotice('Codex guardian history is source-private and was not imported.'),
                   ) if self.payload.guardian_history else ()
        return (Summarized(self.payload.message or self.payload.summary), *private)
class ResponseItemRecord(RolloutRecord, declared_name='response_item'):
    payload: Declared[RolloutItem]

    def entries(self) -> tuple[RolloutItem, ...]:
        return (self.payload,)
ROLLOUT_RECORD = WireModel.adapter(RolloutRecord.declared_union())
class CodexRolloutInstructionReader(RolloutInstructionReader):
    @classmethod
    def instruction_text(cls, raw: bytes, index: int) -> str:
        return ROLLOUT_RECORD.validate_json(raw).instructions()[index].text



@dataclass(frozen=True)
class HistoricalInstruction(UnpublishedRuntimeUpdate):
    """Where one instruction of the source session is, so its exact text can be read later."""
    source: CodexRolloutProvenance

    def add_to(self, history) -> None:
        history.instructions.add(self.source)


class CodexRollout(JsonLinesFile[RolloutRecord], CodexHistory, OfflineHistory):
    """`~/.codex/sessions/.../rollout-*.jsonl`: Codex's stored session, which it appends to while it runs."""

    suffixes = frozenset({'.jsonl'})

    records = ROLLOUT_RECORD
    state = RolloutState

    def facts(self, stream: BinaryIO, boundary: int) -> Iterator[RuntimeUpdate]:
        """The first record names the session; the selected history may start long after it."""
        for offset, raw in self.complete_lines(stream, 0, boundary):
            record = self.decode_line(raw, offset)
            if not self.session.holds(StoredSessionId(record.session.id)):
                raise ValueError('The rollout belongs to a different Codex session.')
            yield from record.updates(self.start_state(), offset)
            return
        raise ValueError('A Codex rollout starts with its session metadata.')

    def record_updates(self, record: RolloutRecord, state: RolloutState, offset: int,
                       raw: bytes) -> Iterator[RuntimeUpdate]:
        yield from record.updates(state, offset)
        digest = TextDigest.hex_of(raw)
        for index, _ in enumerate(record.instructions()):
            yield HistoricalInstruction(CodexRolloutProvenance(
                path=str(self.source.resolve()), instruction=index,
                offset=offset, length=len(raw), sha256=digest))
