"""The connector's serving proof, shared by its CLI and systemd lifecycle."""

from __future__ import annotations

import json
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Self

from python_introspect.nominal.field_codec import (
    Argument,
    FieldCodec,
    MalformedRecord,
    PathText,
)

from agent_comms.errors import RelationViolationError
from agent_comms.execution.child_process import ResidentManager
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.host_services import ServiceNotServingError, SystemdUserService
from agent_comms.installer.active_route import ActiveRoute
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.storage.locked_store import BusStoreFile
from agent_comms.transport.connector_store import (
    ConnectorStore,
    ReadServiceAccess,
    ServiceAccess,
    TemporaryServiceAccess,
)
from agent_comms.transport.connector_verbs import (
    LOOPBACK,
    PORT,
    ConnectorOptions,
    ConnectorVerb,
    ServeEndpoint,
)
from agent_comms.transport.mcp_wire import ToolsCallMessage, ToolsCallReply, ToolsCallResult
from agent_comms.transport.request import ToolCall
from agent_comms.transport.tools.channels import CommsChannelsTool
from agent_comms.transport.watch_url import InboxWatchUrl
from agent_comms_hooks import ToolRefusedError


@dataclass(frozen=True)
class RoundTripResult:
    round_trip: str


@dataclass(frozen=True, kw_only=True)
class ConnectorService:
    """A configured endpoint; proving it needs no invented systemd process identity."""

    launch: LaunchRoot = field(default_factory=ActiveRoute.published_launch)
    store: ConnectorStore = field(default_factory=ConnectorStore.owned)
    port: int = PORT

    def described(self) -> str:
        return f"Connector on port {self.port} for {self.launch.path}"

    @property
    def result(self) -> RoundTripResult:
        return RoundTripResult(f"{CommsChannelsTool.declared_name} answered on port {self.port}")

    def call_mcp(
        self,
        call: ToolsCallMessage,
        *,
        purpose: str,
        grant_type: type[TemporaryServiceAccess] = ReadServiceAccess,
    ) -> ToolsCallResult:
        try:
            with self.store.granted(purpose, grant_type) as token:
                request = urllib.request.Request(
                    f"http://{LOOPBACK}:{self.port}/mcp",
                    data=json.dumps(FieldCodec.encode(call)).encode(),
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                )
                with urllib.request.urlopen(request, timeout=60) as response:
                    reply = FieldCodec.decode(ToolsCallReply, json.load(response)).result
            if reply.is_error:
                raise ServiceNotServingError(
                    f"Connector {purpose} returned an error: "
                    f"{' '.join(item.text for item in reply.content)}"
                )
        except (
            MalformedRecord,
            json.JSONDecodeError,
            OSError,
            RelationViolationError,
            ToolRefusedError,
        ) as error:
            raise ServiceNotServingError(f"Connector {purpose} failed: {error}") from error
        return reply

    def serves(self) -> None:
        call = ToolsCallMessage(jsonrpc="2.0", id=0, params=CommsChannelsTool().called())
        self.call_mcp(call, purpose="round trip", grant_type=ReadServiceAccess)
        print(f"connector round trip: {self.result.round_trip}", file=sys.stderr)

    def watch_url(self, thread: str, *, tool_name: str) -> InboxWatchUrl:
        call = ToolsCallMessage(
            jsonrpc="2.0",
            id=0,
            params=ToolCall(name=tool_name, arguments={"fork": {"name": thread}}),
        )
        reply = self.call_mcp(call, purpose=f"watch {thread}", grant_type=ServiceAccess)
        try:
            return FieldCodec.decode(InboxWatchUrl, reply.structured_content)
        except MalformedRecord as error:
            raise ServiceNotServingError(
                f"Connector watch {thread} returned a malformed watch URL: {error}"
            ) from error


@dataclass(frozen=True)
class SystemdConnectorService(ConnectorService, SystemdUserService):
    """Systemd adds process lifetime to the same configured endpoint and serving proof."""

    program = ConnectorVerb.program
    unit = f"{program}.service"

    def serves(self) -> None:
        super().serves()
        served = BusStoreFile.path_in(self.launch.path)
        published = BusStoreFile.path_in(ActiveRoute.published_launch().path)
        if not RecordedBusIdentity.capture(served).matches(RecordedBusIdentity.capture(published)):
            raise ServiceNotServingError(
                f"Connector on port {self.port} serves {served}; "
                f"published route selects {published}"
            )

    @classmethod
    def running(cls) -> tuple[Self, ...]:
        pid = cls._pid_for(cls.unit)
        return () if pid == 0 else (cls.from_process(pid),)

    @classmethod
    def from_process(cls, pid: int) -> Self:
        # Our installed console script's argv is interpreter, script, verb, options.
        endpoint = ServeEndpoint.parse_serve(cls.running_arguments(pid)[2:])
        return cls(launch=LaunchRoot.from_path(endpoint.root), port=endpoint.port)

    @classmethod
    def for_root(cls, root: Path) -> Self:
        """The running connector serving ``root``."""
        match cls.running():
            case ():
                raise ServiceNotServingError(f"No connector service is running for {root}")
            case (service,):
                served = BusStoreFile.path_in(service.launch.path)
                requested = BusStoreFile.path_in(root)
                if not RecordedBusIdentity.capture(served).matches(
                    RecordedBusIdentity.capture(requested)
                ):
                    raise ServiceNotServingError(
                        f"Connector on port {service.port} serves {served}; requested {requested}"
                    )
                return service
            case services:
                raise ServiceNotServingError(
                    f"Expected one connector service for {root}, found {len(services)}"
                )

    def exec_arguments(self, issuer: str) -> tuple[str, ...]:
        endpoint = ServeEndpoint(root=self.launch.path, port=self.port, issuer=issuer)
        return endpoint.command_arguments()


@dataclass(frozen=True, kw_only=True)
class InstallServiceVerb(ConnectorOptions, declared_name="install-service"):
    """Write and enable the connector's declared unit without starting it."""

    help = "Install the complete user service unit through the current runtime"

    def apply(self, ctx: ConnectorStore) -> int | str:
        service = SystemdConnectorService(
            launch=LaunchRoot.from_path(self.root),
            store=ctx,
            port=self.port,
        )
        ResidentManager.current().install(
            type(service), service.exec_arguments(self.issuer), home=Path.home())
        service.enable()
        print(service.unit_file(Path.home()))
        return 0


@dataclass(frozen=True, kw_only=True)
class RoundTripVerb(ConnectorVerb):
    """The install's serving proof for the connector, run for one root."""

    help = "Prove the running connector service answers for ROOT's bus"
    root: Annotated[
        Path, PathText, Argument(flags=("root",), options={"help": "The comms root it proves"})
    ]
    port: Annotated[
        int, Argument(flags=("--port",), options={"help": "The service's loopback port"})
    ] = PORT

    def apply(self, ctx: ConnectorStore) -> int | str:
        try:
            service = SystemdConnectorService.for_root(self.root)
            if service.port != self.port:
                served = BusStoreFile.path_in(service.launch.path)
                requested = BusStoreFile.path_in(self.root)
                return (
                    f"Connector on port {service.port} serves {served}; "
                    f"requested {requested} on port {self.port}"
                )
            service.serves()
        except ServiceNotServingError as error:
            return str(error)
        print(json.dumps(FieldCodec.encode(service.result)))
        return 0
