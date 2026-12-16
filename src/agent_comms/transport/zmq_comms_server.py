"""Shared ``zmqruntime`` transport layer for unified CLI connections and live server state.

Mirrors OpenHCS's ``zmqruntime`` server/client architecture:

- ``CommsZMQConfig(ZMQConfig)`` owns the bus-scoped IPC/TCP port-pair topology.
- ``CommsZMQServer(ZMQServer)`` serves control/RPC requests (``PING``, ``SHUTDOWN``,
  CLI attach/heartbeat/detach, typed ``ToolRequest`` execution) over the ZMQ REP control
  socket and broadcasts live ``CommsServerEvent`` updates over the ZMQ PUB data socket.
- ``CommsZMQClient(ZMQClient, CoreAccess)`` connects over IPC or TCP (selected via
  ``CliTransportMode``), emits live ``EndpointStartupStatus`` connection feedback,
  executes any Core ``ToolRequest[R] -> R``, and receives live server-state events.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import pickle
import subprocess
import sys
import time
from abc import abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import ClassVar, cast

import zmq
from metaclass_registry.declared_family import DeclaredFamily
from metaclass_registry.mro_dispatch import MroDispatch, handles
from pydantic import JsonValue
from zmqruntime import (
    ControlMessageType,
    EndpointApplication,
    EndpointControlCapability,
    EndpointShutdownMode,
    EndpointShutdownResult,
    EndpointStartupStatusCallback,
    MessageFields,
    PongResponse,
    ProcessIdentity,
    ServerRole,
    ShutdownAck,
    TransportMode,
    WorkerState,
    ZMQClient,
    ZMQConfig,
    ZMQServer,
    resolve_transport_mode,
    serve_forever,
)
from zmqruntime.client import SubprocessEndpointProcess

import agent_comms.transport.served_tools.served  # noqa: F401 - register served tools
import agent_comms.transport.served_tools.ui_reads  # noqa: F401 - register served tools
from agent_comms.comms import Comms
from agent_comms.coordination.errors import CommandFailure
from agent_comms.installer.active_route import CommsRoute
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.thread_settings import CliTransportMode
from agent_comms.transport.request import CoreAccess, ToolRequest
from agent_comms.transport.tool_caller import ToolCaller
from agent_comms.transport.tool_request import ServedRequest
from agent_comms.transport.tool_result import ToolResult
from agent_comms_hooks import CoreCallFailed
from agent_comms.nominal.text_digest import TextDigest

logger = logging.getLogger(__name__)

DEFAULT_COMMS_ZMQ_PORT = 7790
DEFAULT_COMMS_CONTROL_OFFSET = 1000
COMMS_APPLICATION = EndpointApplication(identifier="agent-comms", version="1")


def transport_mode_for_cli(mode: CliTransportMode) -> TransportMode:
    """Project Core's ``CliTransportMode`` onto ``zmqruntime.TransportMode``."""
    return resolve_transport_mode(TransportMode(mode.zmq_transport_name()))


@dataclass(frozen=True, slots=True)
class CommsZMQConfig(ZMQConfig):
    """Bus-root-scoped ZMQ configuration shared by ``CommsZMQServer``, CLIs, and UIs."""

    bus_root: Path = field(default_factory=lambda: Path.home() / ".agent-comms")
    default_port: int = DEFAULT_COMMS_ZMQ_PORT
    control_port_offset: int = DEFAULT_COMMS_CONTROL_OFFSET
    ipc_socket_dir: str = "zmq-ipc"
    ipc_socket_prefix: str = "comms"
    app_name: str = "agent-comms"

    def socket_root(self) -> Path:
        # Linux sockaddr_un.sun_path max is 107 bytes; keep IPC paths well below that bound.
        sample = (
            self.bus_root / self.ipc_socket_dir / f"{self.ipc_socket_prefix}-65535-control.sock"
        )
        if len(str(sample)) <= 100:
            return self.bus_root
        digest = TextDigest.hex_of(str(self.bus_root))[:12]
        return Path.home() / ".cache" / "ac-zmq" / digest

    @classmethod
    def for_root(cls, root: Path, *, port: int = DEFAULT_COMMS_ZMQ_PORT) -> CommsZMQConfig:
        return cls(bus_root=root.resolve(), default_port=port)


@dataclass(frozen=True)
class CliSessionIdentity:
    """Shared thread, client kind, and process identifier fields for a CLI session."""

    __slots__ = ()

    thread_name: str
    client_kind: str
    pid: int


@dataclass(frozen=True, slots=True)
class CliConnectionRecord(CliSessionIdentity):
    """One external CLI session attached to ``CommsZMQServer``."""

    connected_at: float
    last_seen: float

    def touched(self, now: float) -> CliConnectionRecord:
        return replace(self, last_seen=now)

    def to_worker_state(self) -> WorkerState:
        return WorkerState(
            pid=self.pid,
            status=f"{self.client_kind}:{self.thread_name}",
            cpu_percent=0.0,
            memory_mb=0.0,
            create_time=self.connected_at,
        )


@dataclass(frozen=True)
class CommsPongResponse(PongResponse):
    """Extended ``zmqruntime.PongResponse`` carrying live comms server state."""

    bus_root: str = ""
    connected_clis: tuple[str, ...] = ()
    registered_threads: int = 0
    wire_revision: int = 0


class CommsServerEvent(DeclaredFamily, affix="Event"):
    """Live server-state event published over ``CommsZMQServer``'s PUB data socket."""


@dataclass(frozen=True, slots=True)
class ServerReadyEvent(CommsServerEvent):
    bus_root: str
    port: int
    control_port: int
    wire_revision: int


@dataclass(frozen=True, slots=True)
class CliAttachedEvent(CliSessionIdentity, CommsServerEvent):
    connected_count: int


@dataclass(frozen=True, slots=True)
class CliDetachedEvent(CommsServerEvent):
    thread_name: str
    pid: int
    connected_count: int


@dataclass(frozen=True, slots=True)
class ToolExecutedEvent(CommsServerEvent):
    tool_name: str
    caller_thread: str
    ok: bool
    wire_revision: int


class CommsZmqRequest(DeclaredFamily, affix="Request"):
    """Typed control-socket request handled polymorphically by ``CommsZMQServer``."""

    @abstractmethod
    def apply(self, server: CommsZMQServer) -> dict[str, object]: ...


@dataclass(frozen=True, slots=True)
class CliAttachRequest(CliSessionIdentity, CommsZmqRequest):
    def apply(self, server: CommsZMQServer) -> dict[str, object]:
        return server.attach_cli(self.thread_name, self.client_kind, self.pid)


@dataclass(frozen=True, slots=True)
class CliHeartbeatRequest(CommsZmqRequest):
    thread_name: str
    pid: int

    def apply(self, server: CommsZMQServer) -> dict[str, object]:
        return server.heartbeat_cli(self.thread_name, self.pid)


@dataclass(frozen=True, slots=True)
class CliDetachRequest(CommsZmqRequest):
    thread_name: str
    pid: int

    def apply(self, server: CommsZMQServer) -> dict[str, object]:
        return server.detach_cli(self.thread_name, self.pid)


@dataclass(frozen=True, slots=True)
class CommsStatusRequest(CommsZmqRequest):
    def apply(self, server: CommsZMQServer) -> dict[str, object]:
        return server._create_pong_response().to_dict()


@dataclass(frozen=True, slots=True)
class CliToolCallRequest(CommsZmqRequest):
    tool_payload: dict[str, JsonValue]
    caller_thread: str = ""

    def apply(self, server: CommsZMQServer) -> dict[str, object]:
        return server.execute_tool_call(self.tool_payload, self.caller_thread)


class CommsZMQServer(ZMQServer):
    """Unified ``zmqruntime.ZMQServer`` fronting one ``Comms`` bus root.

    - Control socket (REP): built-in ``PING`` -> ``CommsPongResponse``, ``SHUTDOWN`` ->
      ``ShutdownAck``, plus typed ``CommsZmqRequest`` CLI attachment and ``ToolRequest`` RPCs.
    - Data socket (PUB): live ``CommsServerEvent`` broadcast to subscribed CLIs and UIs.
    """

    _server_type: ClassVar[str] = "comms"
    _server_role: ClassVar[ServerRole] = ServerRole.EXECUTION

    def __init__(
        self,
        comms: Comms,
        *,
        port: int = DEFAULT_COMMS_ZMQ_PORT,
        host: str = "127.0.0.1",
        transport_mode: TransportMode | None = None,
        config: CommsZMQConfig | None = None,
        log_file_path: str | None = None,
    ) -> None:
        resolved_config = config or CommsZMQConfig.for_root(comms.root, port=port)
        super().__init__(
            port=port,
            host=host,
            log_file_path=log_file_path,
            data_socket_type=zmq.PUB,
            transport_mode=transport_mode,
            config=resolved_config,
            application=COMMS_APPLICATION,
        )
        self.comms = comms
        self._connected_clis: dict[str, CliConnectionRecord] = {}
        self._started_at = time.monotonic()

    def start(self) -> None:
        super().start()
        self._ready = True
        self.publish_event(
            ServerReadyEvent(
                bus_root=str(self.comms.root),
                port=self.port,
                control_port=self.control_port,
                wire_revision=self._wire_revision(),
            )
        )

    def _wire_revision(self) -> int:
        return int(self.comms.views.latest_sequence())

    def _create_pong_response(self) -> CommsPongResponse:
        records = tuple(self._connected_clis.values())
        return CommsPongResponse(
            port=self.port,
            control_port=self.control_port,
            ready=self._ready,
            server=self.__class__.__name__,
            server_type=self.__class__.server_type(),
            server_role=self.__class__.server_role(),
            control_capabilities=(
                EndpointControlCapability.PING,
                EndpointControlCapability.SHUTDOWN,
                EndpointControlCapability.FORCE_SHUTDOWN,
            ),
            active_executions=len(records),
            workers=tuple(record.to_worker_state() for record in records),
            uptime=max(0.0, time.monotonic() - self._started_at),
            log_file_path=self.log_file_path,
            process_identity=ProcessIdentity.current(),
            application=self.application,
            launch=self.launch,
            bus_root=str(self.comms.root),
            connected_clis=tuple(sorted(self._connected_clis)),
            registered_threads=len(self.comms.registry.all_threads()),
            wire_revision=self._wire_revision(),
        )

    def publish_event(self, event: CommsServerEvent) -> None:
        """Broadcast one live server-state event over the ZMQ PUB data socket."""
        if not self._running or self.data_socket is None:
            return
        encoded = FieldCodec.compact(FieldCodec.encode(event)).encode("utf-8")
        try:
            self.data_socket.send(encoded, flags=zmq.NOBLOCK)
        except zmq.Again:
            logger.debug("Dropped live comms ZMQ event because PUB HWM was reached")

    def attach_cli(self, thread_name: str, client_kind: str, pid: int) -> dict[str, object]:
        now = time.time()
        self._connected_clis[thread_name] = CliConnectionRecord(
            thread_name=thread_name,
            client_kind=client_kind,
            pid=pid,
            connected_at=now,
            last_seen=now,
        )
        self.publish_event(
            CliAttachedEvent(
                thread_name=thread_name,
                client_kind=client_kind,
                pid=pid,
                connected_count=len(self._connected_clis),
            )
        )
        return self._create_pong_response().to_dict()

    def heartbeat_cli(self, thread_name: str, pid: int) -> dict[str, object]:
        now = time.time()
        existing = self._connected_clis.get(thread_name)
        if existing is not None:
            self._connected_clis[thread_name] = existing.touched(now)
        else:
            self._connected_clis[thread_name] = CliConnectionRecord(
                thread_name=thread_name,
                client_kind="cli",
                pid=pid,
                connected_at=now,
                last_seen=now,
            )
        return self._create_pong_response().to_dict()

    def detach_cli(self, thread_name: str, pid: int) -> dict[str, object]:
        self._connected_clis.pop(thread_name, None)
        self.publish_event(
            CliDetachedEvent(
                thread_name=thread_name,
                pid=pid,
                connected_count=len(self._connected_clis),
            )
        )
        return self._create_pong_response().to_dict()

    def execute_tool_call(
        self,
        tool_payload: dict[str, JsonValue],
        caller_thread: str,
    ) -> dict[str, object]:
        """A socket says who is calling but proves nothing, so the call runs as the thread it
        names (or as no thread), never as the owner: an owner-only tool is refused here."""
        request = FieldCodec.decode(ToolRequest, tool_payload)
        tool_name = type(request).declared_name
        try:
            result = ToolCaller.from_actor(caller_thread).invoke(
                ServedRequest.serving(request), self.comms)
        except (ValueError, CommandFailure, OSError, TimeoutError) as error:
            self.publish_event(
                ToolExecutedEvent(
                    tool_name=tool_name,
                    caller_thread=caller_thread,
                    ok=False,
                    wire_revision=self._wire_revision(),
                )
            )
            return {"ok": False, "error": str(error), "error_type": type(error).__name__}
        self.publish_event(
            ToolExecutedEvent(
                tool_name=tool_name,
                caller_thread=caller_thread,
                ok=True,
                wire_revision=self._wire_revision(),
            )
        )
        return {"ok": True, "result": FieldCodec.encode(result)}

    def handle_control_message(self, message: dict) -> dict[str, object]:
        msg_type = message.get(MessageFields.TYPE)
        if msg_type in (
            ControlMessageType.SHUTDOWN.value,
            ControlMessageType.FORCE_SHUTDOWN.value,
        ):
            self.request_shutdown()
            return ShutdownAck(message="Comms ZMQ server shutting down").to_dict()
        request = FieldCodec.decode(CommsZmqRequest, message)
        return request.apply(self)

    def handle_data_message(self, message: dict) -> None:
        del message


class _ControlRequestSender(MroDispatch):
    """MRO boundary check for ``CommsZMQClient.send_data``."""

    def send(self, client: CommsZMQClient, data: object) -> dict[str, object]:
        return self.handler_for(type(data))(self, client, data)

    @handles(CommsZmqRequest)
    def _request(self, client: CommsZMQClient, data: CommsZmqRequest) -> dict[str, object]:
        return client.send_control_request(data)

    @handles(object)
    def _other(self, client: CommsZMQClient, data: object) -> dict[str, object]:
        del client
        raise TypeError(
            f"CommsZMQClient.send_data expects CommsZmqRequest, got {type(data).__name__}"
        )


_CONTROL_REQUEST_SENDER = _ControlRequestSender()


class ZmqToolCallError(RuntimeError, CoreCallFailed):
    """Core answered a tool call over ZMQ with a failure; still the RuntimeError it always was."""


class CommsZMQClient(ZMQClient, CoreAccess):
    """Unified ``zmqruntime.ZMQClient`` + ``CoreAccess`` client for external CLIs and UIs."""

    def __init__(
        self,
        bus_root: Path,
        *,
        port: int = DEFAULT_COMMS_ZMQ_PORT,
        host: str = "127.0.0.1",
        persistent: bool = True,
        transport_mode: TransportMode | None = None,
        config: CommsZMQConfig | None = None,
        connection_status_callback: EndpointStartupStatusCallback | None = None,
        caller_thread: str = "",
    ) -> None:
        resolved_config = config or CommsZMQConfig.for_root(bus_root, port=port)
        self.bus_root = resolved_config.bus_root
        self.caller_thread = caller_thread
        super().__init__(
            port=port,
            host=host,
            persistent=persistent,
            transport_mode=transport_mode,
            config=resolved_config,
            connection_status_callback=connection_status_callback,
        )

    def _spawn_server_process(self) -> SubprocessEndpointProcess:
        cmd = [
            sys.executable,
            "-m",
            __name__,
            "--root",
            str(self.bus_root),
            "--port",
            str(self.port),
            "--host",
            self.host,
            "--transport",
            self.transport_mode.value,
        ]
        proc = subprocess.Popen(cmd, start_new_session=self.persistent)
        return SubprocessEndpointProcess(proc)

    def send_data(self, data: object) -> dict[str, object]:
        return _CONTROL_REQUEST_SENDER.send(self, data)

    def send_control_request(
        self,
        request: CommsZmqRequest,
        *,
        timeout_ms: int = 5000,
    ) -> dict[str, object]:
        control_url = self.endpoint.control_url(self.config)
        ctx = zmq.Context.instance()
        sock = ctx.socket(zmq.REQ)
        sock.setsockopt(zmq.LINGER, 0)
        sock.setsockopt(zmq.SNDTIMEO, timeout_ms)
        sock.setsockopt(zmq.RCVTIMEO, timeout_ms)
        try:
            sock.connect(control_url)
            sock.send(pickle.dumps(FieldCodec.encode(request)))
            reply = pickle.loads(sock.recv())
            if not isinstance(reply, dict):
                raise RuntimeError(f"Unexpected ZMQ control reply: {reply!r}")
            return reply
        finally:
            sock.close(linger=0)

    def status(self, *, timeout_ms: int = 2000) -> CommsPongResponse:
        reply = self.send_control_request(CommsStatusRequest(), timeout_ms=timeout_ms)
        return CommsPongResponse.from_dict(reply)

    def attach_cli(
        self,
        thread_name: str,
        *,
        client_kind: str = "cli",
        pid: int | None = None,
    ) -> CommsPongResponse:
        reply = self.send_control_request(
            CliAttachRequest(
                thread_name=thread_name,
                client_kind=client_kind,
                pid=os.getpid() if pid is None else pid,
            )
        )
        return CommsPongResponse.from_dict(reply)

    def _cli_lifecycle(
        self, request_cls: type[CliHeartbeatRequest | CliDetachRequest], thread_name: str, pid: int
    ) -> CommsPongResponse:
        return CommsPongResponse.from_dict(
            self.send_control_request(request_cls(thread_name=thread_name, pid=pid))
        )

    def heartbeat_cli(self, thread_name: str, *, pid: int | None = None) -> CommsPongResponse:
        return self._cli_lifecycle(CliHeartbeatRequest, thread_name, os.getpid() if pid is None else pid)

    def detach_cli(self, thread_name: str, *, pid: int | None = None) -> CommsPongResponse:
        return self._cli_lifecycle(CliDetachRequest, thread_name, os.getpid() if pid is None else pid)

    def call[R: ToolResult](self, request: ToolRequest[R]) -> R:
        reply = self.send_control_request(
            CliToolCallRequest(
                tool_payload=cast(dict[str, JsonValue], FieldCodec.encode(request)),
                caller_thread=self.caller_thread,
            )
        )
        if not reply.get("ok"):
            raise ZmqToolCallError(f"Comms ZMQ tool call failed: {reply.get('error')}")
        return cast(R, FieldCodec.decode(request.result_type(), reply["result"]))

    def shutdown_server(
        self,
        *,
        mode: EndpointShutdownMode = EndpointShutdownMode.GRACEFUL,
        timeout: float = 5.0,
    ) -> EndpointShutdownResult:
        """Request shutdown of this client's configured ``CommsZMQServer`` endpoint."""
        return self.shutdown_endpoint_on_port(
            port=self.port,
            mode=mode,
            timeout=timeout,
            transport_mode=self.transport_mode,
            host=self.host,
            config=self.config,
        )

    def poll_events(self, *, max_events: int = 32) -> tuple[CommsServerEvent, ...]:
        """Drain queued live ``CommsServerEvent`` broadcasts from the ZMQ SUB socket."""
        if self.data_socket is None:
            return ()
        events: list[CommsServerEvent] = []
        for _ in range(max_events):
            try:
                raw = self.data_socket.recv(flags=zmq.NOBLOCK)
            except zmq.Again:
                break
            events.append(FieldCodec.decode(CommsServerEvent, json.loads(raw.decode("utf-8"))))
        return tuple(events)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the shared zmqruntime comms server.")
    parser.add_argument("--root", type=Path, required=True, help="Comms bus root directory.")
    parser.add_argument("--port", type=int, default=DEFAULT_COMMS_ZMQ_PORT)
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument(
        "--transport",
        choices=("ipc", "tcp"),
        default="ipc",
        help="ZMQ transport mode.",
    )
    args = parser.parse_args(argv)
    comms = Comms(CommsRoute(args.root))
    server = CommsZMQServer(
        comms,
        port=args.port,
        host=args.host,
        transport_mode=TransportMode(args.transport),
    )
    serve_forever(server)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
