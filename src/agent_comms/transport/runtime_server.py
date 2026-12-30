"""The runtime socket: each served request, its context, and the decoding boundary.

Wire declarations stay lightweight in transport. Only the serving boundary acquires
their implementations before binding and applying a request.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
from abc import abstractmethod
from collections.abc import Awaitable, Coroutine
from contextlib import ExitStack, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import Any, Self

from pydantic import BaseModel

from agent_comms.comms import Comms
from agent_comms.transport import serving
from agent_comms.coordination.work import CoordinationWork
from agent_comms.coordination.errors import IdentityConflict, Refused
from agent_comms.errors import RelationViolationError
from agent_comms.messaging.message_files import MAX_SEND_REQUEST_BYTES
from agent_comms.execution.controller import (
    UNBOUND_CONTROLLER,
    Controller,
    ControllerRuntime,
    ControllerSeat,
    SessionUpdateSink,
)
from agent_comms.execution.owner_protocol import (
    ClientLine,
    OwnerFailure,
    OwnerLine,
    OwnerQuestion,
    OwnerResult,
    OwnerUpdate,
)
from agent_comms.execution.questions import Answer, CancelledAnswer, Question
from agent_comms.execution.session_reads import SessionConfigurationSource
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AcpSessionId
from python_introspect.nominal.served_declaration import ServesDeclaration
from agent_comms.planning.command import Command
from agent_comms.registry.registry_document import RegistryEntry
from agent_comms.registry.threads import Thread
from agent_comms.storage.private_path import PrivateSocketRole
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from agent_comms.transport.owner_connection import socket_path
from agent_comms.transport.runtime_request import (
    AttachedResultRuntimeRequest,
    AttachedRuntimeRequest,
    ResultRuntimeRequest,
    RuntimeRequest,
)
from agent_comms.transport.tool_result import DeclaredReply

_LOG = logging.getLogger(__name__)


class UnboundClient(AcpUpdateSink):
    async def publish_update(self, *, session_id: AcpSessionId, update: BaseModel) -> bool:
        raise RuntimeError("An unbound client cannot publish session updates")


_UNBOUND_PUBLICATION_CLIENT = UnboundClient()


class SubscriberClosed(ConnectionError):
    """The attached reader left; the normal end of a subscription, not a failed request."""


@dataclass(frozen=True, kw_only=True)
class ClientAnswer(ClientLine):
    """The person's answer to one question, sent back by the attached controller."""

    id: str
    answer: Answer

    @classmethod
    def cancelled(cls, request_id: str) -> Self:
        return cls(id=request_id, answer=CancelledAnswer())

    def apply_to(self, client: SocketClient) -> None:
        """The first answer wins; a later one for the same question means nothing."""
        pending = client.pending.get(self.id)
        if pending is not None and not pending.done():
            pending.set_result(self.answer)


class SocketClient(Controller, AcpUpdateSink):
    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        transport = writer.transport
        low_water, high_water = transport.get_write_buffer_limits()
        # Reserve one burst from the socket's actual configured send resource.
        # A brief reader pause must not be confused with an abandoned observer.
        # Kernel/transport overrides remain the budget owners; no timer or queue.
        send_bytes = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF)
        transport.set_write_buffer_limits(high=max(high_water, send_bytes), low=low_water)
        self.token = secrets.token_hex(32)
        self.pending: dict[str, asyncio.Future[Answer]] = {}

    def require_current(self, seat: ControllerSeat, session_id: AcpSessionId) -> None:
        if not seat.controller_runtime.is_controller(session_id, self):
            raise IdentityConflict("Selected write controller disconnected")

    async def ask(
        self, seat: ControllerSeat, session_id: AcpSessionId, question: Question,
    ) -> Answer:
        return await seat.controller_runtime.ask(session_id, self, question)

    def departed(self, runtime: ControllerRuntime, session_id: AcpSessionId) -> bool:
        return not runtime.is_controller(session_id, self)

    async def send(self, line: OwnerLine) -> None:
        """Bound this subscriber's output without borrowing the owner turn."""
        if self.writer.is_closing():
            raise SubscriberClosed("Runtime subscriber is closed")
        record = line.wire()
        transport = self.writer.transport
        low_water, high_water = transport.get_write_buffer_limits()
        # One original saved snapshot must fit. Retain the transport's existing
        # configured budget when it is larger; no second output queue is owned.
        transport.set_write_buffer_limits(high=max(high_water, len(record)), low=low_water)
        try:
            self.writer.write(record)
        except (BrokenPipeError, ConnectionResetError) as error:
            raise SubscriberClosed("Runtime subscriber disconnected") from error
        await asyncio.sleep(0)
        _, high_water = transport.get_write_buffer_limits()
        if transport.get_write_buffer_size() > high_water:
            transport.abort()
            self.disconnected()
            raise SubscriberClosed(
                "Runtime subscriber stopped reading; attach to canonical history again"
            )

    async def put(self, question: Question) -> Answer:
        """The answer as the controller sent it; a question it never answers is cancelled."""
        if len(self.pending) >= 4:
            return CancelledAnswer()
        request_id = secrets.token_hex(16)
        future: asyncio.Future[Answer] = (
            asyncio.get_running_loop().create_future()
        )
        self.pending[request_id] = future
        task = asyncio.current_task()
        try:
            await self.send(OwnerQuestion(id=request_id, question=question))
            # Cancellation can race completion of a fast socket handoff.
            # A pending owner cancel must not become a 15-second dialog wait.
            if task is not None and task.cancelling():
                raise asyncio.CancelledError
            reply = await asyncio.wait_for(future, timeout=question.deadline())
            if task is not None and task.cancelling():
                raise asyncio.CancelledError
            return reply
        except (OSError, ConnectionError, TimeoutError):
            if task is not None and task.cancelling():
                raise asyncio.CancelledError from None
            return CancelledAnswer()
        finally:
            self.pending.pop(request_id, None)
            if not future.done():
                future.cancel()

    def disconnected(self) -> None:
        for future in self.pending.values():
            if not future.done():
                # Connection loss is denial, not cancellation of the *owner*
                # turn task. Explicit ACP cancellation must still propagate.
                future.set_result(CancelledAnswer())
        self.pending.clear()

    async def publish_update(self, *, session_id: AcpSessionId, update: BaseModel) -> bool:
        await self.send(OwnerUpdate.of(update))
        return True


class SessionClients(dict[AcpSessionId, set[SocketClient]]):
    """The subscriber collection owns removal and the last-disconnect event."""

    def __init__(self, runtime: RuntimeServer):
        super().__init__()
        self.runtime = runtime

    def disconnect(self, client: SocketClient) -> None:
        for session_id, members in self.items():
            if client in members:
                members.discard(client)
                if not members:
                    del self[session_id]
                    self.runtime.agent.sessions.config.stop_observing_configuration(session_id)
                return


class RuntimeServer(AcpUpdateSink, ControllerRuntime):
    sessions: SessionConfigurationSource[Any]

    def __init__(self, comms: Comms, agent: ControllerSeat):
        self.comms = comms
        self.agent = agent
        self.server: asyncio.Server | None = None
        self.listener = socket.socket(socket.AF_UNIX)
        self.clients = SessionClients(self)
        # Set only while handling a prompt on this particular attachment.
        # Never publish this bearer to ACP metadata, the transcript or other sockets.
        self.controller: ContextVar[Controller] = ContextVar(
            "runtime_permission_controller", default=UNBOUND_CONTROLLER
        )
        self.path = socket_path(comms.root, os.getpid())
        self._resources = ExitStack()

    def bind(self, sessions: SessionConfigurationSource[Any]) -> None:
        self.sessions = sessions

    def background[T](self, work: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        """Launch owner work without inheriting an attached human controller.

        Nobody awaits most owner work, so its failure is logged here; an
        awaiter still receives the exception.
        """
        token = self.controller.set(UNBOUND_CONTROLLER)
        try:
            task = asyncio.create_task(work, name=work.__qualname__)
        finally:
            self.controller.reset(token)
        task.add_done_callback(self._report_failure)
        return task

    @staticmethod
    def _report_failure[T](task: asyncio.Task[T]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            _LOG.error("Owner work %s failed", task.get_name(), exc_info=error)

    def inherit_listener(self, descriptor: int) -> None:
        """Adopt the launcher's already-bound socket, not another readiness flag."""
        self.listener.close()
        self.listener = socket.socket(fileno=descriptor)

    async def start(self) -> None:
        if self.server is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if not self.listener.getsockname():
                address = self._resources.enter_context(PrivateSocketRole.address(self.path))
                self.listener.bind(str(address))
            self.listener.listen()
            self.listener.setblocking(False)
            self.server = await asyncio.start_unix_server(
                self.handle, sock=self.listener, limit=MAX_SEND_REQUEST_BYTES,
                cleanup_socket=False,
            )
        except BaseException:
            self._resources.close()
            raise

    async def publish_update(
        self,
        *,
        session_id: AcpSessionId,
        update: BaseModel,
        _expected_client: SessionUpdateSink | None = _UNBOUND_PUBLICATION_CLIENT,
        _expected_thread: str | None = None,
        _expected_sockets: frozenset[SocketClient] | None = None,
    ) -> bool:
        """Return whether any local transport accepted the update.

        A publisher may pass a bound client/thread snapshot. Recheck at
        the transport entry and before each socket handoff; ACP-only binding
        changes do not take the registry's kernel identity fence. A post-send
        change cannot undo delivery and is checked by the outbox observer.
        """

        def bound() -> bool:
            return _expected_client is _UNBOUND_PUBLICATION_CLIENT or (
                self.agent.current_client is _expected_client
                and self.sessions.binds(session_id, _expected_thread)
            )

        def sockets_bound() -> bool:
            return _expected_sockets is None or self.clients.get(session_id, set()).issubset(
                _expected_sockets
            )

        if not bound() or not sockets_bound():
            return False
        delivered = await self.agent.current_client.publish_update(
            session_id=session_id, update=update)
        # Do not re-resolve the recipient set after an awaited handoff. A
        # socket reattach has a new identity even with the same session ID.
        sockets = (
            tuple(self.clients.get(session_id, ()))
            if _expected_sockets is None
            else tuple(_expected_sockets)
        )
        for socket_client in sockets:
            if not bound() or not sockets_bound():
                return delivered
            if socket_client not in self.clients.get(session_id, ()):
                continue
            try:
                delivered = await socket_client.publish_update(
                    session_id=session_id, update=update,
                ) or delivered
            except SubscriberClosed:
                self.clients.disconnect(socket_client)
        return delivered

    def is_controller(self, session_id: AcpSessionId, controller: SocketClient) -> bool:
        return controller in self.clients.get(session_id, ()) and not controller.writer.is_closing()

    async def ask(
        self, session_id: AcpSessionId, controller: SocketClient, question: Question,
    ) -> Answer:
        if not self.is_controller(session_id, controller):
            return CancelledAnswer()
        reply = await controller.put(question)
        return reply if self.is_controller(session_id, controller) else CancelledAnswer()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client = SocketClient(writer)
        try:
            line = await reader.readline()
            if not line:
                return
            request = FieldCodec.decode(ServedRuntimeRequest, json.loads(line))
            with request.holder.selected():
                context = await request.bind(self, reader, client)
                await request.apply(context)
        except SubscriberClosed:
            pass
        except asyncio.CancelledError:
            pass
        except Refused as error:
            # The reply is the whole answer: a correct refusal is not a fault.
            with suppress(SubscriberClosed):
                await client.send(OwnerFailure.refused(error))
        except BaseException as error:
            # Every failure answers: a request whose reply never comes is "outcome unknown" to
            # its caller even when it failed before changing anything. The client gets only the
            # text, so the fault stays loud on this side.
            with suppress(SubscriberClosed):
                await client.send(OwnerFailure.of(error))
            raise
        finally:
            self.clients.disconnect(client)
            client.disconnected()
            writer.close()

    async def close(self) -> None:
        for clients in self.clients.values():
            for client in clients:
                client.disconnected()
                client.writer.close()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.path.unlink(missing_ok=True)
        self.listener.close()
        self._resources.close()

    def retire_session(self, session_id: AcpSessionId) -> None:
        for client in tuple(self.clients.get(session_id, ())):
            client.disconnected()
            client.writer.close()
            self.clients.disconnect(client)


@dataclass(frozen=True)
class RuntimeRequestContext:
    server: RuntimeServer
    reader: asyncio.StreamReader
    client: SocketClient
    name: str

    async def send(self, line: OwnerLine) -> None:
        await self.client.send(line)


@dataclass(frozen=True)
class AttachedRuntimeRequestContext(RuntimeRequestContext):
    session: AcpSessionId


class ServedRuntimeRequest[Ctx: RuntimeRequestContext](
    Command[Ctx, Awaitable[None]],
    RuntimeRequest,
    metaclass=ServesDeclaration,
    declared_name=None,
):
    @classmethod
    def _member_declarations(cls) -> tuple[type[RuntimeRequest], ...]:
        """Acquire the server's implementations before decoding a wire request.

        Clients only need the transport declarations. The serving boundary acquires
        their implementations through the existing package discovery, not import order.
        """
        cls.discover_package(serving)
        return super()._member_declarations()

    @abstractmethod
    async def bind(
        self, server: RuntimeServer, reader: asyncio.StreamReader, client: SocketClient,
    ) -> Ctx: ...

    def held_by_bus(self, comms: Comms, thread: Thread) -> object:
        """The bus's own answer, for an owner whose state the bus holds (an external CLI; see
        `BusHeldThreadOwnerBinding`). Only a request about that state has one."""
        raise RelationViolationError(
            "This request needs a native owner runtime; the thread's CLI has none.")


class ServedAttachedRuntimeRequest(
    ServedRuntimeRequest[AttachedRuntimeRequestContext],
    AttachedRuntimeRequest,
):
    def require_owner(self, entry: RegistryEntry) -> Thread:
        owner = entry.thread
        if not owner.process_identity.runs_here():
            raise RelationViolationError("This process no longer owns the thread.")
        entry.status.require_running("This process no longer owns the thread.")
        self.captured.require(owner)
        return owner

    async def bind(
        self, server: RuntimeServer, reader: asyncio.StreamReader, client: SocketClient,
    ) -> AttachedRuntimeRequestContext:
        entry = (await CoordinationWork.run_worker(partial(
            server.comms.registry.entry, self.thread,
        ))).entry
        owner = self.require_owner(entry)
        session_id = server.sessions.require_owned_session(entry)
        return AttachedRuntimeRequestContext(server, reader, client, owner.name, session_id)


class ServedResultRuntimeRequest[Ctx: RuntimeRequestContext](
    ServedRuntimeRequest[Ctx],
    ResultRuntimeRequest,
):
    async def apply(self, ctx: Ctx) -> None:
        reply = await self.result(ctx)
        await ctx.send(OwnerResult(result=FieldCodec.encode(reply)))

    @abstractmethod
    async def result(self, ctx: Ctx) -> DeclaredReply: ...


class ServedAttachedResultRuntimeRequest(
    ServedResultRuntimeRequest[AttachedRuntimeRequestContext],
    ServedAttachedRuntimeRequest,
    AttachedResultRuntimeRequest,
):
    pass
