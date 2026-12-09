"""agent-comms-connector: the claude.ai connector, a Streamable HTTP MCP server beside Core.

The server is a transport over the ToolRequest family: ``tools/list`` reports every member
and whether it changes the bus; ``tools/call`` runs ``invoke()`` as the caller identified
by its bearer grant.
OAuth stands in front of every MCP request. An unknown browser waits for the owner's
single-use approval link sent on comms. Its page requires a POST confirmation and then
remembers that browser on this issuer;
subsequent sign-ins need no repeated step. Grant storage retains only secret digests under
``~/.local/state/agent-comms/connector/``.

Usage:
  agent-comms-connector serve --root ROOT [--port PORT] [--issuer URL]
  agent-comms-connector round_trip ROOT [--port PORT]
  agent-comms-connector install-service --root ROOT [--port PORT] [--issuer URL]
  agent-comms-connector revoke
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import signal
import socket
import sys
from abc import abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated, ClassVar, Self

from aiohttp import web
from yarl import URL

from agent_comms.cli_verbs.declared_verb import DeclaredVerb
from agent_comms.comms import Comms
from agent_comms.registry.threads import ExternalThread
from agent_comms.errors import UnexposedToolError
from agent_comms.execution.child_process import (
    OutlivesLauncherLifetime,
    Platform,
    SpawnedProcess,
)
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.installer.native_build_inputs import DetachedChildStdio
from agent_comms.task_attachments.task_sources import OwnerRequestAttachment
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.connector_oauth import (
    ClientRegistration,
    RegisteredClientCredential,
)
from agent_comms.transport.connector_server import Connector
from agent_comms_hooks import ToolRefusedError
from pydantic import JsonValue
from agent_comms.execution.launch_root import started
from agent_comms.host_services import HostService
from agent_comms.installer.active_route import CommsRoute
from agent_comms.messaging.bus_identity import BusIdentityStore
from agent_comms.messaging.channel_targets import NamedTarget
from agent_comms.nominal.declared_family import UnknownFamilyMember
from agent_comms.nominal.field_codec import (
    Argument,
    FieldCodec,
    MalformedRecord,
    PathText,
    UiGrantId,
    WireTransient,
    boundary_decoder,
)
from agent_comms.planning.command import Command
from agent_comms.planning.owner_requests import NewestOpenRequest, RequestSelection
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.transport.connector_caller import (
    CALLER,
    ConnectorCaller,
    ConnectorTool,
    ThreadConnectorTool,
    UiConnectorTool,
)
from agent_comms.transport.connector_profile import (
    MCP_PATH,
    HttpsMcpEndpoint,
    UiConnectionProfile,
    UiGrantSummary,
)
from agent_comms.transport.connector_store import (
    ConnectorStore,
    ConfidentialOAuthClient,
    OAuthClientId,
    OAuthRedirectUri,
    PublicOAuthClient,
    RegisteredClient,
    UiGrantAccess,
    UiReadAccess,
    digest,
)
from agent_comms.transport.held_ui_profiles import HeldUiProfiles
from agent_comms.transport.request import tool_field
from agent_comms.transport.served_endpoints import HttpUrlScheme, ServedEndpoints
from agent_comms.transport.tool_caller import ThreadCaller, ToolCaller
from agent_comms.transport.tool_request import (
    ChannelsArea,
    ConnectorService,
    GoalsArea,
    HostArea,
    MessagesArea,
    NoConnectorService,
    ScreensArea,
    ServedRequest,
    ShortListed,
    ThreadsArea,
    ToolArea,
    ToolArgumentsRefusedError,
    WorkArea,
)
from agent_comms.transport.tool_result import ToolResult
from agent_comms.transport.tools.orders import CommsHeadVerdictTool, HeadVerdictTool
from agent_comms.transport.tools.send import CommsSendTool, SendTool
from agent_comms.transport.tools.commands import SearchToolLookup
from agent_comms.transport.tools.ui_grant import (
    CommsRenewUiGrantTool,
    RenewUiGrantTool,
    UiGrantRenewed,
)

"""A JSON-RPC request id, as the client chose it."""


LOOPBACK = "127.0.0.1"
PORT = 18766


class SystemdSite(web.TCPSite):
    """The listening site notifies its supervisor only after binding succeeds."""

    notify_variable: ClassVar[str] = "NOTIFY_SOCKET"  # systemd's supervisor socket

    async def start(self) -> None:
        await super().start()
        address = os.environ[self.notify_variable]
        target = "\0" + address[1:] if address.startswith("@") else address
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            notify.connect(target)
            notify.sendall(b"READY=1")


@dataclass(frozen=True, kw_only=True)
class ConnectorSendTool(
        MessagesArea,
        ShortListed, SendTool, ConnectorTool, declared_name=CommsSendTool.declared_name):
    request: Annotated[
        RequestSelection,
        *tool_field("Owner request ID; omitted selects the recipient's newest open request"),
    ] = NewestOpenRequest()

    def attachment(self, comms: Comms, target: NamedTarget) -> OwnerRequestAttachment:
        requests = self.request.for_message(comms.goals.todos, target, comms.registry)
        return OwnerRequestAttachment(tuple(request.id for request in requests))


@dataclass(frozen=True, kw_only=True)
class ServedByConnector:
    """A tool that asks the connector serving it; outside a connector call nothing answers."""

    service: Annotated[ConnectorService, WireTransient()] = field(
        default_factory=NoConnectorService, compare=False)

    def served_by(self, service: ConnectorService) -> Self:
        return replace(self, service=service)


@dataclass(frozen=True, kw_only=True)
class ConnectorWatchTool(ServedByConnector, MessagesArea, ThreadConnectorTool,
                         declared_name="comms_watch"):
    label = "Watch Inbox"
    description = (
        "Get a one-use wss:// URL that pushes your inbox, so a message wakes this session. Open it "
        "at once by running agent-comms-inbox-watch URL under your Monitor tool, with the longest "
        "timeout; from an agent-comms checkout, uv run --locked --no-dev agent-comms-inbox-watch URL. "
        "Reading your inbox is not this: only a running watch wakes you. Each message "
        "arrives as an event naming a file to read, and your thread shows as bridged while it runs. "
        "The URL expires in a minute. When the Monitor expires or the watch says it ended, call "
        "this again. Never post the URL anywhere."
    )
    handshake = (
        "Connecting under a name is not done until your inbox watch is open, exactly as a local "
        "session's bridge is: call comms_watch and at once run the URL it returns with "
        "agent-comms-inbox-watch under your Monitor tool (longest timeout), and open it again "
        "whenever it ends. While it runs your thread shows bridged and each message wakes you; "
        "without it you show 'no bridge' whenever you are idle and nothing reaches you."
    )

    def apply(self, comms: Comms, caller: ThreadCaller) -> ToolResult:
        name = caller.identity(comms).name
        comms.registry.require_member(name, ExternalThread)
        return self.service.watch_url(name)


@dataclass(frozen=True, kw_only=True)
class ConnectorRenewUiGrantTool(
        ServedByConnector, ScreensArea, RenewUiGrantTool, UiConnectorTool,
        declared_name=CommsRenewUiGrantTool.declared_name):
    def apply(self, comms: BusContext, caller: ToolCaller) -> UiGrantRenewed:
        """A UI grant acts as itself, so the caller is the grant being renewed."""
        return self.service.ui_renewed(caller.renewed_grant())


@dataclass(frozen=True)
class NamedTool:
    name: str
    does: str
    run_with: str
    """The short list's tool that runs this one: pass this name as its `do`."""


@dataclass(frozen=True)
class DescribedTool(NamedTool):
    takes: dict[str, JsonValue]
    """What the tool is given, as a JSON Schema; it goes in `given`."""


@dataclass(frozen=True)
class ToolsFound(ToolResult):
    tools: tuple[NamedTool, ...]
    described: tuple[DescribedTool, ...]


@dataclass(frozen=True, kw_only=True)
class ToolMenu(ConnectorTool, declared_name=None):
    """A short-list tool that shows other tools. What it shows is what the grant it was
    asked under may call, described as that grant's own list would describe it. Many
    matches are named in a line each; a few come with everything they take, so a broad
    look stays small."""

    described_at_most: ClassVar[int] = 3
    handshake = (
        "Each comms_menu_ tool is everything about one subject: call it with nothing to see "
        "its tools, with `about` to read what one takes, and with `do` and `given` to run "
        "one. comms_find_tool searches all of them."
    )
    grant: Annotated[ConnectorCaller, WireTransient()] = field(default=CALLER, compare=False)

    def asked_by(self, grant: ConnectorCaller) -> Self:
        return replace(self, grant=grant)

    def shown(self, offered: Iterable[type[ServedRequest]], words: str) -> ToolsFound:
        found = tuple(
            NamedTool(tool.declared_name, tool.description, AreaTool.running(tool).declared_name)
            for tool in SearchToolLookup(words).selected(tuple(offered)))
        if len(found) > self.described_at_most:
            return ToolsFound(found, ())
        exposed = self.grant.exposed()
        return ToolsFound((), tuple(
            DescribedTool(
                one.name, one.does, one.run_with, self.grant.input_schema(exposed[one.name]))
            for one in found))


@dataclass(frozen=True, kw_only=True)
class AreaAsk:
    about: Annotated[str, *tool_field(
        "Words to narrow this area's tools to; three or fewer matches come with what each takes"
    )] = ""
    do: Annotated[str, *tool_field(
        "The tool to run, by name. Leave it out to see what this area can do")] = ""
    given: Annotated[dict[str, JsonValue], *tool_field(
        "What the tool named in `do` takes")] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class AreaTool(ShortListed, AreaAsk, ToolMenu, declared_name=None):
    """One short-list tool for everything about one thing. Asked nothing, it shows its area's
    tools. Given `do`, the call is a call of that tool: it decides how the call runs, what it
    may change and what it answers, exactly as when it is called directly. A tool joins an
    area by inheriting it, so nothing here names a tool."""

    area: ClassVar[type[ToolArea]]

    @classmethod
    def offered(cls, grant: ConnectorCaller) -> dict[str, type[ServedRequest]]:
        """The area's tools a menu asked under `grant` shows and runs."""
        return {name: tool for name, tool in grant.exposed().items()
                if issubclass(tool, cls.area) and tool.offered_to(grant)}

    @classmethod
    def running(cls, tool: type[ServedRequest]) -> type[AreaTool]:
        """The area tool that runs `tool`."""
        running, = (one for one in AreaTool.members_with(AreaTool) if issubclass(tool, one.area))
        return running

    @classmethod
    def listed_description(cls, grant: ConnectorCaller) -> str:
        """The list says what the area can do, so a client need not ask before it knows."""
        runs = ", ".join(cls.offered(grant))
        return f"{cls.description} It runs: {runs}. {cls.bus_effect}"

    @classmethod
    def reached(
        cls, arguments: Mapping[str, object], grant: ConnectorCaller,
    ) -> tuple[type[ServedRequest], Mapping[str, object]]:
        keys = {plan.key for plan in FieldCodec.field_plans(AreaAsk)}
        try:
            ask = FieldCodec.decode(
                AreaAsk, {key: value for key, value in arguments.items() if key in keys})
        except MalformedRecord as error:
            raise ToolArgumentsRefusedError(
                f"Invalid {cls.declared_name} arguments: {error}") from error
        if not ask.do:
            return cls, arguments
        offered = cls.offered(grant)
        if ask.do not in offered:
            raise UnexposedToolError(
                f"{cls.declared_name} runs {', '.join(offered)}; it has no {ask.do!r}.")
        rest = {key: value for key, value in arguments.items() if key not in keys}
        return offered[ask.do].reached({**rest, **ask.given}, grant)

    def apply(self, comms: Comms, caller: ToolCaller) -> ToolsFound:
        return self.shown(self.offered(self.grant).values(), self.about)


class MessagesAreaTool(AreaTool, declared_name="comms_menu_messages"):
    label = "Messages"
    description = (
        "Everything about messages beyond sending and the inbox: a conversation's history, "
        "a message's files, what became of a message, why a send was refused, an inbox watch."
    )
    area = MessagesArea


class ThreadsAreaTool(AreaTool, declared_name="comms_menu_threads"):
    label = "Threads"
    description = (
        "Everything about a thread, which is one agent or person on the bus: start, stop, "
        "fork, archive, rename, change its model, tag it, read its turns and transcript."
    )
    area = ThreadsArea


class ChannelsAreaTool(AreaTool, declared_name="comms_menu_channels"):
    label = "Channels"
    description = (
        "Everything about channels: read one, list them, pin and sort them and their "
        "members, saved views and tags."
    )
    area = ChannelsArea


class GoalsAreaTool(AreaTool, declared_name="comms_menu_goals"):
    label = "Goals"
    description = (
        "Everything about goals, which are what a thread is working toward: set, edit, pause, "
        "resume and clear one, report progress, read its history, record a decision, "
        "constraint or subtask."
    )
    area = GoalsArea


class WorkAreaTool(AreaTool, declared_name="comms_menu_work"):
    label = "Board and Orders"
    description = (
        "Everything about the team's work: the board, problems, orders and their delivery, "
        "reviews and verdicts, and how the team is doing."
    )
    area = WorkArea


class HostAreaTool(AreaTool, declared_name="comms_menu_host"):
    label = "Host"
    description = (
        "Everything about the machine the bus runs on: install the latest code, restarts, "
        "resources and logs, background runs, other buses on the tailnet."
    )
    area = HostArea


@dataclass(frozen=True, kw_only=True)
class ConnectorFindToolTool(ShortListed, ToolMenu, declared_name="comms_find_tool"):
    """A search across every area the short list offers."""

    label = "Find a Tool"
    description = (
        "Search every tool on this bus by words from its name or from what it does; every "
        "word must match. Many matches come back as a name and a line each, with the tool "
        "that runs them; three or fewer come with everything they take."
    )
    query: Annotated[str, *tool_field("Words the tool's name or description must contain")] = ""

    def apply(self, comms: Comms, caller: ToolCaller) -> ToolsFound:
        return self.shown(
            (tool for menu in AreaTool.members_with(AreaTool)
             for tool in menu.offered(self.grant).values()),
            self.query)


@dataclass(frozen=True)
class ModelServed(ToolResult):
    """The model-agent bridge serving one thread: its process, its log and what it runs."""

    name: str
    process: ProcessIdentity
    log: str
    endpoint: str
    model: str
    started: bool  # False: a bridge for this name was already alive and was kept


@dataclass(frozen=True, kw_only=True)
class ConnectorServeModelTool(ThreadsArea, ConnectorTool, declared_name="comms_serve_model"):
    """Starts agent-comms-model-agent on the bus host, the machine the connector runs on, so a
    session anywhere can put a served model on the bus without anyone pasting a command
    (Tristan, 2026-11-18: "add a mcp command so it can be run remotely"). The bridge reads the
    bus from this host's disk, which is why it is started here and not by the caller."""

    label = "Serve Model"
    description = (
        "Put an OpenAI-compatible chat model on the bus as a thread, by starting "
        "agent-comms-model-agent on the bus host. Messages to the thread go to the endpoint and "
        "its replies come back on the bus. One bridge per name: calling again for a live name "
        "keeps it unless replace is true (use replace when the endpoint URL changed, or to take "
        "the name over from a stopped thread that is not a bridge, such as a fork). Returns "
        "the bridge's process and log path. Changes the bus."
    )
    name: Annotated[str, *tool_field("Thread name the model answers as, e.g. rl2")]
    endpoint: Annotated[str, *tool_field("OpenAI-compatible chat/completions URL")]
    model: Annotated[str, *tool_field("Model id the endpoint serves, e.g. rl2")]
    channels: Annotated[str, *tool_field(
        "Comma-separated channels the thread joins, e.g. #model_test")] = ""
    max_tokens: Annotated[int, *tool_field(
        "Reply token budget; leave room for long thinking")] = 12000
    replace: Annotated[bool, *tool_field(
        "Stop a live bridge for this name and start a new one; a stopped non-bridge thread "
        "of this name is deleted so the bridge can hold it")] = False

    state_directory: ClassVar[str] = "model-agents"

    def apply(self, comms: Comms, caller: ThreadCaller) -> ToolResult:
        try:
            HttpUrlScheme.for_url_scheme(URL(self.endpoint).scheme)
        except UnknownFamilyMember as error:
            raise ToolRefusedError(
                f"endpoint must be an http(s) URL, not {self.endpoint!r}"
            ) from error
        directory = comms.root / self.state_directory
        directory.mkdir(mode=0o700, exist_ok=True)
        record, log = directory / f"{self.name}.json", directory / f"{self.name}.log"
        live = self.live_bridge(record)
        if live is not None and not self.replace:
            return ModelServed(self.name, live, str(log), self.endpoint, self.model, started=False)
        if live is not None:
            live.signal(signal.SIGTERM)
            Platform.current().wait_any_exited((live,), 10.0)
        command = (
            sys.executable, "-m", "agent_comms.cli_bridges.model_agent_client",
            "--name", self.name, "--endpoint", self.endpoint, "--model", self.model,
            "--max-tokens", str(self.max_tokens), "--channels", self.channels,
            "--root", str(comms.root), *(("--takeover",) if self.replace else ()),
        )
        with log.open("ab") as output:
            child = SpawnedProcess.launch(
                command, stdio=DetachedChildStdio(stdout=output),
                lifetime=OutlivesLauncherLifetime)
        record.write_text(json.dumps(FieldCodec.encode(child.identity)), encoding="utf-8")
        return ModelServed(self.name, child.identity, str(log), self.endpoint, self.model,
                           started=True)

    @staticmethod
    def live_bridge(record: Path) -> ProcessIdentity | None:
        """The recorded bridge if that exact process (pid and start time) is still running."""
        if not record.is_file():
            return None
        identity = FieldCodec.decode(ProcessIdentity, json.loads(record.read_text(encoding="utf-8")))
        return identity if identity.alive() else None


@dataclass(frozen=True, kw_only=True)
class ConnectorHeadVerdictTool(WorkArea, HeadVerdictTool, ConnectorTool,
                               declared_name=CommsHeadVerdictTool.declared_name):
    """Director and native callers share the same persisted verdict and publication path."""


@dataclass(frozen=True, kw_only=True)
class ConnectorVerb(
    DeclaredVerb, Command[ConnectorStore, int | str],
    affix="Verb", discovery_package=HostService.__module__,
):
    """One connector command: its options are its fields, and its parser comes from them."""

    program: ClassVar[str] = "agent-comms-connector"

    @abstractmethod
    def apply(self, ctx: ConnectorStore) -> int | str: ...

    @classmethod
    def tool(cls) -> str:
        return cls.program


@dataclass(frozen=True, kw_only=True)
class ConnectorRootOptions(ConnectorVerb, declared_name=None):
    root: Annotated[
        Path,
        PathText,
        Argument(flags=("--root",), options={"help": "Explicit Comms root"}),
    ]


@dataclass(frozen=True, kw_only=True)
class ConnectorOptions(ConnectorRootOptions, declared_name=None):
    """The endpoint's CLI fields and their declared argument spelling."""

    port: Annotated[
        int,
        Argument(
            flags=("--port",), options={"help": "The loopback port it listens on"}
        ),
    ] = PORT
    issuer: Annotated[
        str,
        Argument(
            flags=("--issuer",), options={"help": "Public origin the OAuth metadata names"}
        ),
    ] = f"http://{LOOPBACK}:{PORT}"

    def command_arguments(self) -> tuple[str, ...]:
        return (self.declared_name, *(word for plan in FieldCodec.field_plans(type(self))
                for word in (Argument.declared(plan.annotation).flags_for(plan.name)[0],
                             str(plan.current(self)))))


@dataclass(frozen=True, kw_only=True)
class ServeVerb(ConnectorOptions):
    help = f"Serve MCP on {LOOPBACK}:{PORT}{MCP_PATH}"

    def apply(self, ctx: ConnectorStore) -> int | str:
        # Serving is where a bus's identity is minted: the read that answers it is a read,
        # and this runs once per Core rather than once per client that asks.
        BusIdentityStore.minted_for(self.root)
        connector = Connector(ctx, self.issuer.rstrip("/"), self.root)
        app = connector.application()
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
        asyncio.run(self.serve(app, connector))
        return 0

    async def serve(self, app: web.Application, connector: Connector) -> None:
        """Bind, then report ready, so a restart returns only once the port answers."""
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, stopped.set)
        # A stuck handler has to be named while it is still stuck: the access line prints
        # only once the handler ends. py-spy answers the other half, a handler blocked in a
        # synchronous call, and cannot see a suspended coroutine at all, because it reads
        # thread stacks and an awaiting coroutine sits on none.
        loop.add_signal_handler(signal.SIGUSR1, connector.log_pending, "asked what it is doing")
        try:
            await SystemdSite(runner, LOOPBACK, self.port).start()
            connector.helper_start.prepare()
            await stopped.wait()
            connector.log_pending()
        finally:
            await runner.cleanup()
            await asyncio.to_thread(connector.helper_start.retire)


@dataclass(frozen=True, kw_only=True)
class RegisterClientVerb(ConnectorVerb, declared_name="register-client"):
    """Register a client whose host cannot use the advertised dynamic endpoint."""

    help = "register a static OAuth client and print its one-time credential"
    client_name: Annotated[
        str, Argument(flags=("--name",), options={"help": "OAuth client display name"}),
    ]
    redirect_uris: Annotated[
        tuple[OAuthRedirectUri, ...],
        Argument(flags=("--redirect-uri",), options={
            "nargs": "+", "help": "HTTPS or native loopback callback URI",
        }),
    ]
    confidential: Annotated[
        bool, Argument(flags=("--confidential",), options={
            "action": "store_true", "help": "issue a client secret",
        }),
    ] = False

    def apply(self, ctx: ConnectorStore) -> int | str:
        registration = ClientRegistration(self.redirect_uris, self.client_name)
        client_id = OAuthClientId(secrets.token_urlsafe(16))
        client_secret = secrets.token_urlsafe(32) if self.confidential else ""
        authentication = (
            ConfidentialOAuthClient(digest(client_secret))
            if self.confidential else PublicOAuthClient()
        )
        client = RegisteredClient(
            registration.client_name,
            registration.redirect_uris,
            authentication,
        )
        credential = RegisteredClientCredential(client_id, client_secret)
        ctx.update(lambda grants: DocumentChange(
            replace(grants, clients=grants.clients | {str(client_id): client}), credential
        ))
        print(FieldCodec.compact(FieldCodec.encode(credential), allow_nan=False))
        return 0


@dataclass(frozen=True, kw_only=True)
class GrantUiVerb(ConnectorRootOptions, declared_name="grant-ui"):
    help = "Provision a private, expiring UI profile with the selected server authority"

    endpoint: Annotated[
        HttpsMcpEndpoint,
        Argument(flags=("--endpoint",), options={"help": "Public HTTPS MCP resource URL"}),
    ]
    profile: Annotated[
        Path, PathText,
        Argument(flags=("--profile",), options={"help": "New private profile; never overwritten"}),
    ]
    seconds: Annotated[
        int, Argument(flags=("--seconds",), options={
            "help": f"Lifetime, at most {UiGrantAccess.maximum_seconds} seconds"}),
    ] = UiGrantAccess.default_seconds
    access: Annotated[
        type[UiGrantAccess],
        Argument(flags=("--access",), options={"help": "Declared UI grant capability"}),
    ] = UiReadAccess

    def apply(self, ctx: ConnectorStore) -> int | str:
        """The grant is output, printed like round-trip's; a returned string is a refusal."""
        namespace = RegistryStore.at(self.root).privacy().namespace
        profile = ctx.publish_ui_profile(
            namespace, self.endpoint, self.profile, self.seconds, self.access)
        print(FieldCodec.compact(FieldCodec.encode(profile), allow_nan=False))
        return 0


@dataclass(frozen=True, kw_only=True)
class OfferUiVerb(ConnectorVerb, declared_name="offer-ui"):
    help = "Hand a UI profile to a caller that reached this machine's tailnet-only endpoint"

    # No --root: the machine being asked knows which one it serves, and a caller across the
    # tailnet cannot name a path in someone else's home without restating it.
    port: Annotated[
        int, Argument(flags=("--port",), options={
            "help": "The connector port whose served endpoints decide this"}),
    ] = PORT
    seconds: Annotated[
        int, Argument(flags=("--seconds",), options={
            "help": f"Lifetime, at most {UiGrantAccess.maximum_seconds} seconds"}),
    ] = UiGrantAccess.offered_seconds
    access: Annotated[
        type[UiGrantAccess],
        Argument(flags=("--access",), options={"help": "Declared UI grant capability"}),
    ] = UiReadAccess

    def apply(self, ctx: ConnectorStore) -> int | str:
        """The profile itself is printed, secret included, which `grant-ui` never does.

        `grant-ui` writes the secret into a private file and prints only a summary, because
        its caller is a person at a terminal with scrollback. This verb's caller is a machine
        that just reached a tailnet-only endpoint of ours and is asking to hold a bus: the
        profile is the answer to that request, and the channel carrying it is theirs. A
        public endpoint refuses here (`ProfileOffer`), because reaching one proves nothing
        about who asked.
        """
        def emit(served):
            namespace = RegistryStore.at(CommsRoute.current().root).privacy().namespace
            resource = URL(served.target.url).with_path(MCP_PATH)
            profile = ctx.offer_ui_profile(
                namespace, HttpsMcpEndpoint(resource), self.seconds, self.access)
            print(FieldCodec.compact(FieldCodec.encode(profile), allow_nan=False))
            return 0

        return ServedEndpoints.offered(self.port).apply_offer(emit)


@dataclass(frozen=True, kw_only=True)
class HoldUiVerb(ConnectorVerb, declared_name="hold-ui"):
    help = "Hold a UI profile this machine was given, so a UI here can open its bus"

    profile: Annotated[
        Path, PathText,
        Argument(flags=("--profile",), options={"help": "The private profile file to hold"}),
    ]

    def apply(self, ctx: ConnectorStore) -> int | str:
        """Decode before holding, so a file that is not a profile is refused where it is
        named rather than when a picker tries to open its bus. The held name is the
        profile's own endpoint and grant, so nothing a caller types can leave the
        directory and two grants for one host do not collide."""
        held = UiConnectionProfile.read(self.profile)
        match held.endpoint.url.host:
            case str() as host:
                destination = HeldUiProfiles.directory() / f"{host}-{held.credential.grant_id}.json"
            case _:
                return f"{held.endpoint.url} names no host to hold it under"
        print(FieldCodec.compact(FieldCodec.encode(UiGrantSummary(
            held.credential.grant_id, held.credential.namespace,
            held.credential.expires_at, held.write_new(destination),
            issued=held.credential.issued,
        )), allow_nan=False))
        return 0


@dataclass(frozen=True, kw_only=True)
class RevokeUiVerb(ConnectorVerb, declared_name="revoke-ui"):
    help = "Revoke one UI grant by public ID, leaving other grants untouched"

    grant_id: Annotated[
        UiGrantId, Argument(flags=("--grant",), options={"help": "Public UI grant ID, not its secret"}),
    ]

    def apply(self, ctx: ConnectorStore) -> int | str:
        ctx.revoke_ui(self.grant_id)
        return 0


@dataclass(frozen=True, kw_only=True)
class RevokeThreadVerb(ConnectorVerb, declared_name="revoke-thread"):
    help = "Revoke one thread's token, leaving every other grant untouched"

    thread: Annotated[str, Argument(flags=("--thread",), options={"help": "Bus thread whose token to revoke"})]

    def apply(self, ctx: ConnectorStore) -> int | str:
        ctx.thread_revoked(self.thread)
        return 0


@dataclass(frozen=True, kw_only=True)
class RevokeVerb(ConnectorVerb):
    help = "Revoke every issued token, code and trusted browser"

    def apply(self, ctx: ConnectorStore) -> int | str:
        ctx.update(lambda grants: DocumentChange.to(replace(
            grants, requests={}, codes={}, access={}, refresh={}, trusted_browsers={}
        )))
        return 0


@boundary_decoder
def main(argv: Sequence[str] | None = None) -> int | str:
    arguments = sys.argv[1:] if argv is None else argv
    started()
    return ConnectorVerb.parse(arguments).apply(ConnectorStore.owned())
