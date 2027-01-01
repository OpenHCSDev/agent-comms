"""Per-input native socket and call identities, shared by declared tool policies."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import struct
from abc import ABC, abstractmethod
from collections.abc import Callable
from contextlib import AsyncExitStack, ExitStack
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Generic, TypeVar

from acp.schema import AgentMessageChunk, TextContentBlock
from pydantic import JsonValue
from python_introspect.nominal.async_types import UnitTask
from python_introspect.nominal.field_codec import FieldCodec, MalformedRecord
from python_introspect.nominal.lifecycle_capability import Complete

from agent_comms.coordination.database import CoordinationStore
from agent_comms.errors import RelationViolationError
from agent_comms.execution.async_retirement import join_retirement
from agent_comms.execution.controller import SessionUpdateSink
from agent_comms.execution.native_pi import SessionLaunchSource
from agent_comms.execution.owner_protocol import ControllerTokenText
from agent_comms.execution.pi_events import ToolExecutionEnd, ToolExecutionStart
from agent_comms.execution.pi_payloads import AssistantMessage
from agent_comms.messaging.message_files import MAX_SEND_REQUEST_BYTES
from agent_comms.nominal.field_codec import AcpSessionId, InputId
from agent_comms.storage.private_path import PrivateDirectoryRole, PrivateSocketRole
from agent_comms.team.pi_rule_gate import PiRuleGate
from agent_comms.transport.native_owner_request import OwnerContextRequest
from agent_comms.transport.native_tool_call import (
    DuplicateToolCallIdentity,
    NativeToolCall,
    SelectedToolBusy,
    ToolOutcomeUnknown,
)
from agent_comms.transport.native_tool_mode import OwnerToolConnection, ToolTransportEndpoint
from agent_comms.transport.tool_declaration import SelectedToolDenied
from agent_comms_hooks import ToolRefusedError


class AcpUpdateSink(SessionUpdateSink):
    """ACP transports wrap the shared fact encoding in their SDK envelope."""

    async def publish_metadata(
        self, *, session_id: AcpSessionId, metadata: dict[str, JsonValue],
    ) -> bool:
        return await self.publish_update(
            session_id=session_id,
            update=AgentMessageChunk(
                session_update="agent_message_chunk",
                content=TextContentBlock(type="text", text=""),
                field_meta=metadata,
            ),
        )


_LOG = logging.getLogger(__name__)


Call = TypeVar("Call", bound=NativeToolCall)


class ToolConnectionOutcome(ABC):
    """One response attempt decides whether the owner still has a writer to close."""

    @classmethod
    async def send(
        cls, writer: asyncio.StreamWriter, response: dict[str, object], answer: str
    ) -> ToolConnectionOutcome:
        try:
            writer.write((json.dumps(response) + "\n").encode("ascii"))
            await writer.drain()
        except ConnectionError:
            return ToolChildGone(answer)
        return ToolAnswerSent()

    @abstractmethod
    def close(self, ownership: ExitStack) -> None: ...


class ToolAnswerSent(ToolConnectionOutcome):
    def close(self, ownership: ExitStack) -> None:
        ownership.close()


@dataclass(frozen=True)
class ToolChildGone(ToolConnectionOutcome):
    answer: str

    def close(self, ownership: ExitStack) -> None:
        # asyncio has already closed the failed transport. Do not close it or
        # await its failed close future a second time.
        ownership.pop_all()
        _LOG.warning(
            "The Pi child stopped waiting for a tool check before its answer " "(%s) could be sent",
            self.answer,
        )


@dataclass(frozen=True, slots=True)
class ToolCallIdentity:
    """A provider call id in the assistant tool round that declared it."""

    round_number: int
    call_id: str


@dataclass(frozen=True)
class NativeToolRound(Generic[Call]):
    """One admitted assistant tool round; retain its call identities, not an answer copy."""

    number: int
    declared: tuple[Call, ...]

    @classmethod
    def decode(
        cls,
        number: int,
        assistant: AssistantMessage,
        decode_call: Callable[[object, object, object], Call],
    ) -> NativeToolRound[Call]:
        declared: list[Call] = []
        seen: set[str] = set()
        for item in assistant.parts:
            for tool_call in item.tool_calls():
                call = decode_call(tool_call.id, tool_call.name, tool_call.arguments)
                if call.call_id in seen:
                    raise DuplicateToolCallIdentity(call.call_id)
                seen.add(call.call_id)
                declared.append(call)
            item.require_tool_round_allowed()
        if not declared:
            raise SelectedToolDenied("Native tool round has no declared call")
        return cls(number, tuple(declared))


class NativeToolCallTable(dict[ToolCallIdentity | str, Call]):
    """Broker-owned identities and lifecycle objects for every native tool round."""

    def __init__(self) -> None:
        # A request has only a call id until the native message declares its
        # round. Keep that unresolved identity in this same table; socket
        # arrival must never assign the next observed round number.
        super().__init__()
        self.rounds: list[NativeToolRound[Call]] = []

    def decode_round(
        self,
        assistant: AssistantMessage,
        decode_call: Callable[[object, object, object], Call],
    ) -> NativeToolRound[Call]:
        round = NativeToolRound.decode(len(self.rounds), assistant, decode_call)
        if self.rounds:
            for call in self.rounds[-1].declared:
                call.progress.observation.require(Complete, ToolOutcomeUnknown())
        return round

    def announce(self, round: NativeToolRound[Call]) -> None:
        if round.number != len(self.rounds):
            raise SelectedToolDenied("Native tool round sequence changed")
        identities = tuple(ToolCallIdentity(round.number, call.call_id) for call in round.declared)
        resolved: list[Call] = []
        for identity, candidate in zip(identities, round.declared, strict=True):
            existing = self.get(identity.call_id)
            if existing is not None:
                existing.correlate(candidate)
                resolved.append(existing)
            else:
                resolved.append(candidate)
        announced = NativeToolRound(round.number, tuple(resolved))
        for call in announced.declared:
            call.announce()
        for identity, call in zip(identities, resolved, strict=True):
            self.pop(identity.call_id, None)
            self[identity] = call
        self.rounds.append(announced)

    def call_for(self, candidate: Call) -> Call:
        if self.rounds:
            current_identity = ToolCallIdentity(self.rounds[-1].number, candidate.call_id)
            current = self.get(current_identity)
            if current is not None and current.accepts_current_request(candidate):
                return current
        existing = self.get(candidate.call_id)
        if existing is not None:
            existing.correlate(candidate)
            return existing
        self[candidate.call_id] = candidate
        return candidate

    def identity_for(self, call: Call) -> ToolCallIdentity:
        """Check permission only after this exact declared call has started."""
        identity, current = self.require_current(
            call.call_id, "Native tool request has no declared round"
        )
        if current is not call:
            raise SelectedToolDenied("Native tool request belongs to another round")
        return identity

    def require_current(self, call_id: str, missing_message: str) -> tuple[ToolCallIdentity, Call]:
        if self.rounds:
            identity = ToolCallIdentity(self.rounds[-1].number, call_id)
            call = self.get(identity)
            if call is not None:
                return identity, call
        raise SelectedToolDenied(missing_message)

    def require(self, round_number: int, call_id: str) -> Call:
        return self[ToolCallIdentity(round_number, call_id)]


class ToolListener:
    """One private endpoint and joined resource lifetime, independent of child binding."""

    @classmethod
    def create(cls, directory: Path) -> ToolListener:
        return cls(directory, os.urandom(32).hex())

    def __init__(self, directory: Path, token: str) -> None:
        try:
            ControllerTokenText.decode(token)
        except MalformedRecord as error:
            raise ValueError("Selected tool transport requires a random 256-bit token") from error
        self.session_directory = Path(directory).absolute()
        self.token = token
        self._resources = AsyncExitStack()
        refusal = SelectedToolDenied("Selected tool requires a peer-credential Unix socket")
        if not hasattr(socket, "SO_PEERCRED"):
            raise refusal
        PrivateDirectoryRole.require(
            self.session_directory.lstat(), RelationViolationError("Selected tool socket parent is not private"))
        if self.session_directory.resolve() != self.session_directory:
            raise SelectedToolDenied("Selected tool socket parent is not private")
        with ExitStack() as prepared:
            directory = self.session_directory / self.token[:32]
            os.mkdir(directory, 0o700)
            prepared.callback(directory.rmdir)
            self.path = directory / "s"
            self.address = prepared.enter_context(PrivateSocketRole.address(self.path))
            self.socket = prepared.enter_context(socket.socket(socket.AF_UNIX))
            self.socket.bind(str(self.address))
            prepared.callback(self.path.unlink, missing_ok=True)
            os.chmod(self.path, 0o600)
            self._resources.enter_context(prepared.pop_all())

    @property
    def connection(self) -> OwnerToolConnection:
        return OwnerToolConnection(str(self.address), self.token)

    async def listen(self, transport: ToolTransport) -> None:
        try:
            self.server = await asyncio.start_unix_server(
                transport._handle,
                sock=self.socket,
                limit=transport.max_request + 1,
                start_serving=False,
                cleanup_socket=False,
            )
            self._resources.push_async_callback(transport._drain_calls)
            self._resources.push_async_callback(self.server.wait_closed)
            self._resources.push_async_callback(transport._drain_handlers)
            self._resources.callback(self.server.close)
            await self.server.start_serving()
        except BaseException:
            await self.close()
            raise

    @cached_property
    def _retirement(self) -> UnitTask:
        return asyncio.create_task(self._resources.aclose())

    async def close(self) -> None:
        await join_retirement(self._retirement)


@dataclass(frozen=True)
class UnboundToolTransport(ToolTransportEndpoint, Generic[Call]):
    """A prepared endpoint cannot accept requests until its actual child exists."""

    listener: ToolListener
    bind: Callable[[int], ToolTransport[Call]]

    @property
    def connection(self) -> OwnerToolConnection:
        return self.listener.connection

    async def bind_process(self, pid: int) -> ToolTransport[Call]:
        transport = self.bind(pid)
        await transport.start()
        return transport


class ToolTransport(Generic[Call]):
    """A child-bound request policy. An instance always has its authenticated PID."""

    max_request = MAX_SEND_REQUEST_BYTES
    turn: SessionLaunchSource

    @property
    def retainable(self) -> bool:
        return True

    @classmethod
    async def open(cls, turn: SessionLaunchSource, ownership, *policy) -> UnboundToolTransport:
        listener = ToolListener.create(turn.launch.session.directory)
        ownership.push_async_callback(listener.close)

        def bind(pid: int):
            transport = cls(listener, *policy, pid=pid)
            transport.turn = turn
            return transport

        return UnboundToolTransport(listener, bind)

    def __init__(self, listener: ToolListener, *, pid: int) -> None:
        self.listener = listener
        self.expected_pid = pid
        self.calls: NativeToolCallTable[Call] = NativeToolCallTable()
        self._handlers: set[asyncio.Task] = set()

    def decode_call(self, call_id: object, name: object, arguments: object) -> Call:
        raise SelectedToolDenied("Native tools are disabled for this input")

    def decode_request(self, record: object) -> Call:
        raise SelectedToolDenied("Native tools are disabled for this input")

    async def allow(self, round_number: int, call: Call) -> None:
        raise SelectedToolDenied("Native tools are disabled for this input")

    def validate_round(self, round: NativeToolRound[Call]) -> None:
        """Apply policy-specific limits after full decode and before any state transition."""

    def announce(self, assistant: AssistantMessage) -> None:
        round = self.calls.decode_round(assistant, self.decode_call)
        self.validate_round(round)
        self.calls.announce(round)

    def tool_started(self, event: ToolExecutionStart) -> None:
        # The call decoders validate the call's fields as Pi sent them.
        candidate = self.decode_call(
            FieldCodec.encode(event.tool_call_id), FieldCodec.encode(event.tool_name), event.args
        )
        _, call = self.calls.require_current(
            candidate.call_id, "Native tool start has no declared call"
        )
        call.correlate(candidate)
        call.start()

    def tool_finished(self, event: ToolExecutionEnd, input_id: InputId) -> None:
        identity, call = self.calls.require_current(
            FieldCodec.encode(event.tool_call_id), "Native tool terminal has no declared call"
        )
        call.finish(
            FieldCodec.encode(event.tool_name),
            FieldCodec.encode(event.is_error),
            CoordinationStore.path_in(self.turn.launch.root),
            input_id,
            identity.round_number,
        )

    def assert_complete(self) -> None:
        for call in self.calls.values():
            call.progress.observation.require(Complete, ToolOutcomeUnknown())

    async def judge(self, call: Call) -> None:
        """Refuse a call before its policy is asked; an ungated transport leaves it to `allow`."""
        return

    async def handle_request(self, raw: bytes) -> dict[str, object]:
        if len(raw) > self.max_request or not raw.endswith(b"\n"):
            raise SelectedToolDenied("Native owner request is incomplete or oversized")
        record = FieldCodec.parse(raw)
        # This is the one foreign-message boundary. Context queries do not
        # announce a model call, reserve room, or consume a tool slot.
        match record:
            case {"context": _}:
                request = FieldCodec.decode(OwnerContextRequest, record)
                request.require_token(self.listener.token)
                return await self.context_reply(request)
            case _:
                return await self.handle_tool_request(record)

    async def context_reply(self, request: OwnerContextRequest) -> dict[str, object]:
        raise SelectedToolDenied("Private context needs a bound Core thread")

    async def handle_tool_request(self, record: object) -> dict[str, object]:
        call = self.calls.call_for(self.decode_request(record))
        return await self.authorize_call(call)

    async def authorize_call(self, call: Call) -> dict[str, object]:
        await call.authorize(
            lambda: self.judged_allow(self.calls.identity_for(call).round_number, call))
        return {"ok": True}

    async def judged_allow(self, round_number: int, call: Call) -> None:
        """Inside the call's one claim, so a refusal is the call's own failed terminal."""
        await self.judge(call)
        await self.allow(round_number, call)

    @staticmethod
    def failure_response(error: Exception) -> dict[str, object]:
        return {"ok": False, "error": str(error)}

    async def start(self) -> None:
        await self.listener.listen(self)

    async def close(self) -> None:
        await self.listener.close()

    async def _drain_calls(self) -> None:
        """Retire policy-owned call resources after handler and server retirement."""

    async def _drain_handlers(self) -> None:
        handlers = tuple(self._handlers)
        for task in handlers:
            task.cancel()
        if handlers:
            await asyncio.gather(*handlers, return_exceptions=True)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._handlers.add(task)
        try:
            with ExitStack() as connection:
                connection.callback(writer.close)
                outcome = await self._reply(reader, writer)
                outcome.close(connection)
        finally:
            self._handlers.discard(task)

    async def _reply(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> ToolConnectionOutcome:
        try:
            if not self.listener.server.is_serving():
                raise SelectedToolDenied("Owner tool socket is closed")
            sock = writer.get_extra_info("socket")
            pid, uid, _gid = struct.unpack(
                "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
            )
            if pid != self.expected_pid or uid != os.geteuid():
                raise SelectedToolDenied("Selected tool peer is not the launched Pi child")
            try:
                raw = await asyncio.wait_for(reader.readline(), timeout=10)
            except ConnectionError:
                return ToolChildGone("unanswered")
            response = await self.handle_request(raw)
            answer = "allowed" if response.get("ok") is True else "refused"
        except SelectedToolBusy as error:
            response = error.socket_response()
            answer = "refused"
        except (ToolRefusedError, MalformedRecord) as error:
            # Only declared denials and malformed child input become a refusal.
            # Owner defects propagate; they never become a successful answer.
            response = self.failure_response(error)
            answer = "refused"
        return await ToolConnectionOutcome.send(writer, response, answer)


class GatedToolTransport(ToolTransport[Call]):
    """A transport exposing model tools to Pi. Every call any of its policies receives is judged
    against the thread's dealt rules first, before a room wait, a claim or a slot is spent."""

    def __init__(self, listener: ToolListener, gate: PiRuleGate, *, pid: int) -> None:
        super().__init__(listener, pid=pid)
        self.rule_gate = gate

    async def context_reply(self, request: OwnerContextRequest) -> dict[str, object]:
        return await request.context.reply(self.rule_gate)

    async def judge(self, call: Call) -> None:
        self.calls.identity_for(call)
        await self.rule_gate.judge_call(call)
