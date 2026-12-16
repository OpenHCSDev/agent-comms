"""HTTP/MCP connector server, observation relay, and approval audiences."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import logging
import secrets
import socket
import time
import multiprocessing
import os
import signal
import threading
from abc import abstractmethod
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from multiprocessing import forkserver, util
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Protocol, cast
from urllib.parse import unquote

from aiohttp import BasicAuth, web
from aiohttp.client_exceptions import ClientConnectionResetError
from aiohttp.typedefs import Handler
from aiohttp.web_urldispatcher import AbstractResource, ResourceRoute, SystemRoute
from metaclass_registry.declared_family import DeclaredFamily, UnknownFamilyMember
from yarl import URL

from agent_comms.cli_bridges.claude_transcript import WATCH_REPLACED
from agent_comms.cli_bridges.inbox_watch import InboxWatch, OpenWatch, WatchRoute, WatchTickets
from agent_comms.cli_bridges.open_viewer import OpenObservation, OpenViewer
from agent_comms.comms import Comms, client_wire, wire
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.service_passes import ServicePassStore
from agent_comms.execution.async_retirement import join_retirement
from agent_comms.execution.child_process import HelperStart
from agent_comms.execution.config_options import ConfigOptions
from agent_comms.execution.git_child import GitChildren, OwnedGitOpening
from agent_comms.execution.process_identity import IS_POSIX
from agent_comms.execution.watch_passes import ConnectorWatch, Watch
from agent_comms.installer.active_route import CommsRoute, resolve_comms_route
from agent_comms.messaging.bus_identity import BusIdentityStore
from agent_comms.messaging.message_files import MAX_SEND_REQUEST_BYTES
from agent_comms.messaging.messages import QuestionKind
from agent_comms.nominal.async_types import UnitTask
from agent_comms.nominal.field_codec import FieldCodec, MalformedRecord, UiGrantId
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.service_sender import ServiceSender
from agent_comms.storage.locked_store import DocumentChange
from agent_comms.transport.connector_caller import ConnectorCaller, ConnectorTool, GrantRefusedError
from agent_comms.transport.connector_oauth import (
    ClientRegistration,
    OAuthError,
    ResourceMetadata,
    ServerMetadata,
    TokenGrant,
)
from agent_comms.transport.connector_profile import MCP_PATH, OBSERVE_PATH, SHORT_MCP_PATH
from agent_comms.transport.connector_store import (
    CODE_SECONDS,
    ApprovalQueueFull,
    ApprovalRefused,
    AuthorizationQuery,
    ConnectorGrants,
    ConnectorStore,
    OAuthClientId,
    TrustedBrowser,
    digest,
)
from agent_comms.transport.mcp import (
    InvalidRequestError,
    McpError,
    McpErrorReply,
    McpMessage,
    McpServer,
    MethodNotFoundError,
    ParseError,
)
from agent_comms.transport.mcp_wire import AnsweredCall, JsonRpcId, ServerInfo, declared
from agent_comms.transport.progress import CancellableWireExport, WireExportObserver
from agent_comms.transport.provider_login_wire import PROVIDER_LOGIN_PATH
from agent_comms.transport.tool_request import ConnectorService, ServedRequest
from agent_comms.transport.tools.ui_grant import UiGrantRenewed
from agent_comms.transport.watch_url import InboxWatchUrl
from agent_comms.ui_model.observation_service import OBSERVATION_PRELOAD_MODULE, serve_encoded
from agent_comms.ui_model.observation_wire import (
    WEBSOCKET_HEARTBEAT_SECONDS,
    WEBSOCKET_MAX_MESSAGE_BYTES,
    RelayConnection,
    relay_frames,
)
import codecs
import errno
from contextlib import AsyncExitStack
from aiohttp import WSMsgType
from agent_comms.execution.antigravity_acp_process import AntigravityAcpPool
from agent_comms.execution.login import LoginInvocation
from agent_comms.execution.native_arguments import ModelProvider
from agent_comms.execution.provider_account import DEFAULT_PROVIDER_ACCOUNT, LoginAction, SignInAction
from agent_comms.execution.pty_process import PtyProcess
from agent_comms.transport.provider_login_wire import (
    ExitedLoginOutput,
    LoginGeometry,
    LoginTerminal,
    OpenProviderLogin,
    ProviderLoginInput,
    ProviderLoginOutput,
    TextLoginOutput,
)
from abc import ABC
from contextlib import AbstractAsyncContextManager, nullcontext

class RouteBound(ABC):
    """Whether a route staying open this long is a defect or its job.

    Measured on 2026-11-08 from this connector's own access lines: POST /mcp answered
    25,836 requests at p50 0.019s, p99 0.287s, p999 0.888s, and the one hang at 6883.222s.
    GET /observe answered 140 at p50 6.823s, p99 2036.403s, up to 2830.038s, because
    staying open is what it is for. One bound over both would call 140 healthy observes
    overdue, so the route owns this and nothing global can.
    """

    __slots__ = ()

    @abstractmethod
    def overdue(self, waited: float) -> bool: ...

    @abstractmethod
    def answering(self, waited: float) -> AbstractAsyncContextManager[object]:
        """Bounds the wait for an answer, never the work: a call stays in self.calls and
        stop_calls still joins it, so a mutation finishes even when the request gives up."""
class BoundedRoute(RouteBound):
    """A route that answers and returns, bounded at 60s.

    Not a tuned number. Over three days and 31,465 POST /mcp samples, seven ran past five
    seconds, the longest healthy one 29.993s, and exactly one passed sixty: the 6883.222s
    hang. So this fails nothing that has ever worked.
    """

    __slots__ = ()
    seconds: ClassVar[float] = 60.0

    def overdue(self, waited: float) -> bool:
        return waited > self.seconds

    def answering(self, waited: float) -> AbstractAsyncContextManager[object]:
        return asyncio.timeout(max(0.0, self.seconds - waited))
class LongLivedRoute(RouteBound):
    """A route whose request is meant to outlive the exchange: an observation or a watch."""

    __slots__ = ()

    def overdue(self, waited: float) -> bool:
        return False

    def answering(self, waited: float) -> AbstractAsyncContextManager[object]:
        return nullcontext()
BOUNDED_ROUTE = BoundedRoute()
LONG_LIVED_ROUTES: Mapping[str, RouteBound] = MappingProxyType(
    {OBSERVE_PATH: LongLivedRoute(), PROVIDER_LOGIN_PATH: LongLivedRoute(),
     "/watch/{ticket}": LongLivedRoute()})
class RequestWait(ABC):
    """How long a running task's request has been unanswered.

    A task the loop reports may be a watch, a tool call or a request handler, and only the
    last has a request behind it. The absent member answers for the others, so the report
    asks one question instead of testing for a missing entry.
    """

    __slots__ = ()

    def waited(self, now: float) -> str:
        return ""
class NoRequest(RequestWait):
    """This task answers no request: a watch, a helper or a tool call."""

    __slots__ = ()
NO_REQUEST = NoRequest()
@dataclass(frozen=True, slots=True, kw_only=True)
class RunningRequest(RequestWait):
    """A request this process accepted and has not answered yet.

    log_route already holds the one fact a hang needs and prints it only once the handler
    ends: on 2026-11-08 a POST /mcp ran 6883 seconds and its access line never appeared, so
    nothing said how long it had been stuck. Carrying it here puts the age beside the phase.
    """

    method: str
    template: str
    started: float
    bound: RouteBound = BOUNDED_ROUTE

    def waited(self, now: float) -> str:
        elapsed = now - self.started
        overdue = " OVERDUE" if self.bound.overdue(elapsed) else ""
        return f"{overdue} {elapsed:.3f}s into {self.method} {self.template},"


@dataclass(frozen=True)
class ProviderLoginSession(LoginTerminal):
    process: PtyProcess
    viewer: web.WebSocketResponse

    @classmethod
    async def carry(cls, viewer: web.WebSocketResponse, configuration: ConfigOptions) -> None:
        opening = FieldCodec.decode(OpenProviderLogin, await viewer.receive_json())
        action_cls = LoginAction.member_named(opening.action) if opening.action else SignInAction
        if opening.provider == "antigravity":
            await AntigravityAcpPool.retire_account(opening.account)
            if opening.account == DEFAULT_PROVIDER_ACCOUNT:
                external = AntigravityAcpPool.external_antigravity_pids()
                if external:
                    pids_text = ", ".join(str(pid) for pid in external)
                    notice = (
                        f"[agent-comms] Note: another Antigravity (agy) process is running outside Comms "
                        f"(PIDs: {pids_text}). Close it before signing into 'default' so it cannot overwrite "
                        f"the refreshed OAuth token, or sign into a named account instead.\r\n"
                    )
                    await viewer.send_json(FieldCodec.encode(TextLoginOutput(notice)))
        storage = ModelProvider.configured(opening.provider).account_storage
        had_credentials = (
            action_cls.preserves_existing_credentials()
            and storage.has_credentials(opening.account)
        )
        try:
            invocation = LoginInvocation.for_config(
                configuration,
                opening.provider,
                account=opening.account,
                action=action_cls,
            )
            async with AsyncExitStack() as cleanup:
                process = await PtyProcess.acquire(
                    invocation.command,
                    env=invocation.env,
                    cwd=None,
                    width=opening.geometry.width,
                    height=opening.geometry.height,
                    cleanup=cleanup,
                )
                session = cls(process, viewer)
                async with asyncio.TaskGroup() as tasks:
                    inputs = tasks.create_task(session.read_inputs())
                    output = tasks.create_task(session.read_output())
                    exited = tasks.create_task(process.child.wait())
                    try:
                        done, _ = await asyncio.wait(
                            (inputs, exited), return_when=asyncio.FIRST_COMPLETED,
                        )
                        if inputs in done:
                            inputs.result()
                        else:
                            outcome = exited.result()
                            # An exited leader's descendants must not hold its slave
                            # open and keep either the terminal or credentials alive.
                            await process.child.stop()
                            await output
                            await session.send(ExitedLoginOutput(outcome))
                    finally:
                        inputs.cancel()
                        output.cancel()
                        exited.cancel()
        finally:
            storage.cleanup_unauthenticated(opening.account, had_credentials=had_credentials)

    async def send(self, output: ProviderLoginOutput) -> None:
        await self.viewer.send_json(FieldCodec.encode(output))

    async def read_inputs(self) -> None:
        async for frame in self.viewer:
            if frame.type is not WSMsgType.TEXT:
                raise ValueError("Provider login accepts declared JSON terminal records")
            await FieldCodec.decode(ProviderLoginInput, frame.json()).apply(self)

    async def read_output(self) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            try:
                chunk = await self.process.reader.read(65536)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                # Linux reports PTY slave closure as EIO rather than EOF.
                chunk = b""
            if not chunk:
                if text := decoder.decode(b"", final=True):
                    await self.send(TextLoginOutput(text))
                return
            if text := decoder.decode(chunk):
                await self.send(TextLoginOutput(text))

    async def write(self, text: str) -> None:
        encoded = memoryview(text.encode("utf-8"))
        offset = 0
        while offset < len(encoded):
            written = await self.process.write(encoded[offset:])
            if not written:
                raise BrokenPipeError("The provider-login terminal stopped accepting input")
            offset += written

    def resize(self, geometry: LoginGeometry) -> None:
        self.process.resize(geometry.width, geometry.height)



class _ForkServerState(Protocol):
    _lock: threading.Lock
    _forkserver_pid: int | None
    _forkserver_alive_fd: int | None
    _forkserver_address: str | bytes | None
    _forkserver_authkey: bytes | None


@dataclass(frozen=True)
class ForkserverHelper(HelperStart):
    """Helpers forked from a single-threaded forkserver that preloads its modules once.

    A long-lived server (such as the connector serving remote ``/observe`` sockets) cannot
    fork from itself once its event loop and thread pool are running, yet spawning a fresh
    interpreter per reconnect pays the full import and schema-discovery graph on every drop.
    A forkserver imports ``preload`` once and forks each helper warm; ``retire`` closes its
    alive pipe and stops a still-preloading forkserver so server shutdown never waits out an
    in-flight import.
    """

    preload: tuple[str, ...] = ()

    def context(self) -> multiprocessing.context.ForkServerContext:
        context = multiprocessing.get_context("forkserver")
        context.set_forkserver_preload(list(self.preload))
        return context

    def prepare(self) -> None:
        super().prepare()
        if IS_POSIX:
            self.context()
            forkserver.ensure_running()

    def retire(self) -> None:
        if not IS_POSIX:
            return
        server = cast(_ForkServerState, forkserver._forkserver)
        with server._lock:
            pid = server._forkserver_pid
            if pid is None:
                return
            alive_fd = server._forkserver_alive_fd
            address = server._forkserver_address
            server._forkserver_alive_fd = None
            server._forkserver_pid = None
            server._forkserver_address = None
            server._forkserver_authkey = None
        if alive_fd is not None:
            os.close(alive_fd)
        reaped, _ = os.waitpid(pid, os.WNOHANG)
        if reaped == 0:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
            with suppress(ChildProcessError):
                os.waitpid(pid, 0)
        if address is not None and not util.is_abstract_socket_namespace(address):
            with suppress(FileNotFoundError):
                os.unlink(address)


@dataclass(frozen=True)
class ApprovalLink:
    """The approval route's payload, decoded once at the HTTP boundary."""

    request_id: str
    secret: str = field(repr=False)
    route: ClassVar[str] = "/approve/{request_id}/{secret}"


class ApprovalAudience(DeclaredFamily, affix="Audience"):
    """Who may read a one-use approval link, decided by what reaching this connector proved.

    `transport/served_endpoints.py` already owns that distinction for this machine's URLs:
    reaching a tailnet-only one means tailscale admitted the caller's machine first
    (`TailnetServed.profile_offer`), while a Funnel URL "proves nothing about its caller".
    Tailscale marks every Funnel request with its own header, so the same rule decides it
    per request, once, at the HTTP boundary.
    """

    funnel_header: ClassVar[str] = "Tailscale-Funnel-Request"

    @classmethod
    def of(cls, request: web.Request) -> ApprovalAudience:
        """Only tailscale sets this header, and only on the way in from the internet; a
        caller cannot clear it, and adding it only gives itself the stricter member."""
        return PublicAudience() if cls.funnel_header in request.headers else TailnetAudience()

    @abstractmethod
    def deliver(self, connector: Connector, client: str, link: str) -> str:
        """Hand the link to whoever may read it and answer with the page that says so."""


@dataclass(frozen=True, slots=True)
class TailnetAudience(ApprovalAudience):
    """Came in over the tailnet, which tailscale admitted before this connector saw it. The
    person at that browser is the owner, so sending them elsewhere to fetch their own link
    protects nobody and is the step that strands them when comms cannot deliver."""

    def deliver(self, connector: Connector, client: str, link: str) -> str:
        return (f"<p>Approve {html.escape(json.dumps(client))} and remember this browser:</p>"
                f'<p><a href="{html.escape(link)}">{html.escape(link)}</a></p>')


@dataclass(frozen=True, slots=True)
class PublicAudience(ApprovalAudience):
    """Came in through Funnel, where anyone who knows the hostname can reach `/authorize`.
    Showing the link here would let a stranger approve their own browser, so only the owner's
    own comms thread reads it."""

    def deliver(self, connector: Connector, client: str, link: str) -> str:
        connector.request_approval(client, link)
        return ("<p>An approval link was sent to the owner on comms.</p>"
                "<p>Open that link and confirm to connect and remember this browser.</p>")


class ApprovalSender(ServiceSender):
    """Who the connector is when it speaks for itself, the way `installer (service)` does.

    `CALLER` stays the authority a granted token acts as, which is a real agent on this bus.
    Borrowing it to send the owner's sign-in link meant any bus without an agent of that name
    answered with a 500. Kept off `Connector` because its OAuth client-registration route is
    already named `register`, and one class cannot own two facts under one name.
    """

    sender: ClassVar[str] = "connector"


@dataclass(frozen=True)
class Connector(ConnectorService, McpServer):
    """The MCP endpoint and the OAuth authorization server in front of it."""

    heartbeat_seconds: ClassVar[float] = WEBSOCKET_HEARTBEAT_SECONDS
    """How often a connector WebSocket is pinged; a peer that misses the pong is dropped."""
    stack_frames: ClassVar[int] = 6
    """How deep a still-running task's stack is reported; the innermost frames name its phase."""
    helper_start: ClassVar[HelperStart] = ForkserverHelper((OBSERVATION_PRELOAD_MODULE,))
    """How a remote viewer's observation process starts."""

    store: ConnectorStore
    issuer: str
    root: Path
    watches: Mapping[type[Watch], Watch] = field(
        default_factory=lambda: MappingProxyType({
            member: member() for member in Watch.members_with(ConnectorWatch)
        }),
        init=False, repr=False, compare=False,
    )

    calls: dict[
        asyncio.Task[AnsweredCall], type[ServedRequest] | type[ConnectorTool],
    ] = field(
        default_factory=dict, init=False, repr=False, compare=False,
    )
    running_requests: dict[asyncio.Task[object], RequestWait] = field(
        default_factory=dict, init=False, repr=False, compare=False,
    )
    """Requests accepted and not yet answered, by the task answering each."""
    observed: dict[JsonRpcId, CancellableWireExport] = field(
        default_factory=dict, init=False, repr=False, compare=False,
    )
    git_children: GitChildren = field(default_factory=GitChildren, init=False, repr=False, compare=False)

    watch_tasks: set[UnitTask] = field(
        default_factory=set, init=False, repr=False, compare=False,
    )
    open_viewers: list[OpenViewer] = field(
        default_factory=list, init=False, repr=False, compare=False,
    )
    """Every long-lived socket this process is serving, so the stop can end all of them."""

    def announces(self) -> str:
        """Read at each handshake rather than held: the identity is minted when serving
        starts, and a root prepared under this process should not keep answering that it
        has none."""
        return BusIdentityStore.serving(self.root).announced(str(self.root))

    def server_info(self) -> ServerInfo:
        """Distinct per-bus serverInfo.name so multi-connector clients (e.g. Gemini Custom
        Connected Apps) do not reject a second bus as already connected under "agent-comms".

        Prefer the public issuer's first DNS label when served on a named host (matching the
        tailnet machine name like ``ts-gaming`` or ``laptop`` even when ``platform.node()``
        differs), and fall back to the bus identity's own server_name on loopback/IP issuers.
        """
        host = (URL(self.issuer).host or "").strip()
        if host and host.lower() != "localhost":
            try:
                ipaddress.ip_address(host)
            except ValueError:
                return ServerInfo(name=f"agent-comms-{host.split('.', 1)[0]}")
        return ServerInfo(name=BusIdentityStore.serving(self.root).server_name())

    @cached_property
    def watch_tickets(self) -> WatchTickets:
        return WatchTickets(self.store)

    def watch_url(self, thread: str, root: Path) -> InboxWatchUrl:
        del root
        return self.watch_tickets.issued(thread, URL(self.issuer))

    def ui_renewed(self, grant_id: UiGrantId) -> UiGrantRenewed:
        return UiGrantRenewed(self.store.ui_renewed(grant_id))

    async def inbox_watch(self, request: web.Request) -> web.WebSocketResponse:
        """The ticket in the path is the only credential; log_route logs the route's template.
        A newer socket for a thread replaces the older one, as a re-armed watch does."""
        route = FieldCodec.decode(WatchRoute, dict(request.match_info))
        # Both write the connector's store, so they run off the loop.
        ticket = await asyncio.to_thread(self.watch_tickets.taken, route.ticket)
        thread = ticket.thread
        offer = await asyncio.to_thread(self.watch_tickets.reconnect, thread, URL(self.issuer))
        logging.info("Watch for %s opened on %s", thread, ticket.opened_on)
        # A transcript line holds whatever a tool returned, far past aiohttp's 4 MiB default.
        viewer = web.WebSocketResponse(heartbeat=self.heartbeat_seconds, max_msg_size=WEBSOCKET_MAX_MESSAGE_BYTES)
        await viewer.prepare(request)
        watch = OpenWatch(thread=thread, viewer=viewer, handler=request.task)
        replaced = tuple(held for held in self.open_viewers if held.watching(thread))
        self.open_viewers.append(watch)
        for held in replaced:
            await held.viewer.close(code=WATCH_REPLACED, message=b"replaced by a newer watch")
        try:
            await ticket.opened(offer, viewer)
            await InboxWatch(thread, self.root, offer).carried(viewer)
        finally:
            self.open_viewers.remove(watch)
            # The access log says only that the socket ended; this says which side ended it.
            logging.info("Watch for %s ended with close code %s; error %r",
                         thread, viewer.close_code, viewer.exception())
        return viewer

    def waited(self, task: asyncio.Task[object], now: float) -> str:
        """How long this task's request has been unanswered, for a task that is one."""
        return self.running_requests.get(task, NO_REQUEST).waited(now)

    def still_running(self) -> str:
        """Every task this process has not finished, and where each one is sitting.

        The collections below name the work they own, and on 2026-11-08 that was not enough:
        a POST /mcp stayed open 6883 seconds and the stop reported "pending tools: none",
        because the handler that never finished is a request task and neither self.calls nor
        self.watch_tasks holds one. The event loop already tracks every task, so this asks
        the loop rather than adding a third registry.

        Each line reads leaf first, and the leaf is the phase: a completed access line is
        only printed once the handler ends, so that frame is the one fact no journal can
        carry. asyncio.capture_call_graph owns walking a suspended await chain to reach it.
        Task.get_stack does not: on a handler awaiting session claim awaiting a body read it
        returns the handler frame alone, which names the task and not where it is stuck.
        """
        running = []
        now = time.monotonic()
        for task in sorted(asyncio.all_tasks(), key=lambda pending: pending.get_name()):
            if task.done():
                continue
            graph = asyncio.capture_call_graph(task, limit=self.stack_frames)
            where = " <- ".join(
                f"{entry.frame.f_code.co_name}"
                f" at {entry.frame.f_code.co_filename}:{entry.frame.f_lineno}"
                for entry in (graph.call_stack if graph is not None else ())
            )
            running.append(f"  {task.get_name()}:{self.waited(task, now)} "
                           f"{where or 'awaiting, no python frame'}")
        return "\n".join(running) or "  none"

    def log_pending(self, reason: str = "stopping") -> None:
        """The existing task owners name pending work; idle watches may also be listed."""
        logging.info("Connector %s; pending tools: %s; pending watches: %s\nstill running:\n%s",
                     reason,
                     ", ".join(tool.declared_name for task, tool in self.calls.items()
                               if not task.done()) or "none",
                     ", ".join(sorted(task.get_name() for task in self.watch_tasks
                                      if not task.done())) or "none",
                     self.still_running())

    async def call(
        self, tool: type[ServedRequest] | type[ConnectorTool],
        arguments: Mapping[str, object], caller: ConnectorCaller, observer: WireExportObserver,
    ) -> AnsweredCall:
        """Start once; a disconnected HTTP client cannot abandon its write.

        The route's bound lives in log_route, around the whole handler, so a request that
        stalls before ever reaching here is bounded too. The shield is this method's own
        job and stays: when that bound gives up, `pending` keeps running, self.calls still
        holds it and stop_calls still joins it, so a mutation under way finishes.
        """
        if self.git_children.closing.is_set():
            raise web.HTTPServiceUnavailable(text="Connector is stopping")
        with OwnedGitOpening(self.git_children).bound():
            pending = asyncio.create_task(tool.run_async(partial(self.invoke, tool, arguments, caller, observer)))
        self.calls[pending] = tool
        pending.add_done_callback(self.calls.pop)
        return await asyncio.shield(pending)

    async def begin_shutdown(self, app: web.Application) -> None:
        """Close acquisition launches before any shutdown hook can join entered work."""
        retirement = self.git_children.start_shutdown()
        for task in self.watch_tasks:
            task.cancel()
        for held in tuple(self.open_viewers):
            await held.ended()
        await join_retirement(retirement)

    async def stop_calls(self, app: web.Application) -> None:
        """The runner has stopped accepting: drop readers and join declared mutations."""
        pending = tuple(self.calls.items())
        for call, tool in pending:
            tool.cancel_on_shutdown(call)
        await asyncio.gather(*(call for call, tool in pending), return_exceptions=True)

    def resource_metadata_url(self, address: str = "") -> str:
        """Where a client reads which resource `address` is; unnamed, the MCP address."""
        return f"{self.issuer}/.well-known/oauth-protected-resource{address}"

    @contextmanager
    def opened_wire(self) -> Iterator[Comms]:
        """Open data at the served root; each caller checks its own access."""
        with client_wire(self.root) as comms:
            yield comms

    @contextmanager
    def service_wire(self) -> Iterator[Comms]:
        """A service pass selects its explicit root without borrowing a request route.

        Waiting with a client route borrowed would hold up its replacement. The
        pass inherits the bus's hold wait; requests retain client_wire's fast refusal.
        """
        yield wire(self.root)

    def invoke(
        self, tool: type[ServedRequest] | type[ConnectorTool], arguments: Mapping[str, object],
        caller: ConnectorCaller, observer: WireExportObserver,
    ) -> AnsweredCall:
        tool.require_entry_open(self.root)
        with self.opened_wire() as comms:
            acting, rest = caller.acting(arguments)
            caller.prepare_call(comms, acting)
            request = tool.decoded(comms, rest).bound(observer).served_by(self).asked_by(caller)
            return caller.answered_call(request, comms, acting)

    def cancel_call(self, request_id: JsonRpcId) -> None:
        """A cancel names a running observed call by its request id; any other call runs on."""
        self.observed.get(request_id, CancellableWireExport()).cancel()

    def application(self) -> web.Application:
        self.store.read()  # Refuse an unreadable store before binding any port.
        app = web.Application(middlewares=[self.log_route], client_max_size=MAX_SEND_REQUEST_BYTES)
        app.cleanup_ctx.append(self.watch_orders)
        app.on_shutdown.append(self.begin_shutdown)
        app.on_shutdown.append(self.stop_calls)
        app.add_routes(
            [
                web.get("/.well-known/oauth-protected-resource", self.resource_metadata),
                web.get(f"/.well-known/oauth-protected-resource{MCP_PATH}", self.resource_metadata),
                web.get("/.well-known/oauth-authorization-server", self.server_metadata),
                web.post("/register", self.register),
                web.get("/authorize", self.authorize, allow_head=False),
                web.get(
                    ApprovalLink.route, self.approve,
                    name=self.approve.__name__, allow_head=False,
                ),
                web.post(ApprovalLink.route, self.confirm),
                web.post("/token", self.token),
                web.post(MCP_PATH, self.mcp),
                web.get(MCP_PATH, self.sign_in_first),
                web.get(
                    f"/.well-known/oauth-protected-resource{SHORT_MCP_PATH}",
                    self.resource_metadata),
                web.post(SHORT_MCP_PATH, self.short_mcp),
                web.get(SHORT_MCP_PATH, self.short_sign_in_first),
                web.get(OBSERVE_PATH, self.observe),
                web.get(PROVIDER_LOGIN_PATH, self.provider_login),
                web.get("/watch/{ticket}", self.inbox_watch),
            ]
        )
        return app

    @web.middleware
    async def log_route(self, request: web.Request, handler: Handler) -> web.StreamResponse:
        """One line per request naming its route template: paths and queries carry one-use secrets
        and OAuth values, and headers carry bearer tokens, so none of them is logged."""
        match request.match_info.route:
            case ResourceRoute(resource=AbstractResource(canonical=template)):
                pass
            case SystemRoute():
                template = "unmatched"
            case _:
                raise TypeError("Unsupported aiohttp route")
        started = time.monotonic()
        status = web.HTTPInternalServerError.status_code
        answering = asyncio.current_task()
        # This line prints only once the handler ends, so a handler that never ends is
        # invisible here. The same facts go where a stuck one can be asked for them.
        bound = LONG_LIVED_ROUTES.get(template, BOUNDED_ROUTE)
        self.running_requests[answering] = RunningRequest(
            method=request.method, template=template, started=started, bound=bound)
        try:
            # The whole handler, not just the tool call inside it. A request stalls in
            # bearer_caller, request.json or session dispatch long before it reaches
            # call(), so a bound that started there left an unfinished authenticated body
            # waiting forever (codex-latency, 2026-11-08). One scope owns this; call()
            # keeps only its shield, so a tool already running still finishes.
            async with bound.answering(0.0):
                response = await handler(request)
            status = response.status
            return response
        except TimeoutError:
            status = web.HTTPGatewayTimeout.status_code
            logging.warning("%s %s passed its route's bound; still running:\n%s",
                            request.method, template, self.still_running())
            raise web.HTTPGatewayTimeout(
                text=f"{request.method} {template} has not answered within its deadline; "
                     "work already started is shielded and will finish.") from None
        except web.HTTPException as refusal:
            status = refusal.status
            raise
        finally:
            self.running_requests.pop(answering, None)
            elapsed = time.monotonic() - started
            # A request that answers late still answered, so this reports and refuses
            # nothing: the route decides whether its own duration is news.
            logging.log(
                logging.WARNING if bound.overdue(elapsed) else logging.INFO,
                "%s %s %s %.3fs", request.method, template, status, elapsed)

    async def watch_orders(self, app: web.Application) -> AsyncIterator[None]:
        """Core owns both order maintenance and the teammate's changed-rule wakes."""
        passes = ServicePassStore.at(self.root)
        with OwnedGitOpening(self.git_children).bound():
            self.watch_tasks.update(
                asyncio.create_task(Coordination.watch_worker(
                    watch, self.service_wire, passes), name=type(watch).__name__)
                for watch in self.watches.values()
            )
        try:
            yield
        finally:
            for task in self.watch_tasks:
                task.cancel()
            for task in self.watch_tasks:
                with suppress(asyncio.CancelledError):
                    await task
            self.watch_tasks.clear()

    async def resource_metadata(self, request: web.Request) -> web.Response:
        """The resource is the address the metadata path names; unnamed, the MCP address."""
        address = request.path.removeprefix(self.resource_metadata_url().removeprefix(self.issuer))
        return web.json_response(FieldCodec.encode(
            ResourceMetadata(f"{self.issuer}{address or MCP_PATH}", (self.issuer,))))

    async def server_metadata(self, request: web.Request) -> web.Response:
        return web.json_response(FieldCodec.encode(ServerMetadata(
            self.issuer, f"{self.issuer}/authorize", f"{self.issuer}/token",
            f"{self.issuer}/register")))

    async def register(self, request: web.Request) -> web.Response:
        try:
            asked = await request.json()
            registration = FieldCodec.decode(
                ClientRegistration, declared(ClientRegistration, asked)
            )
        except (MalformedRecord, json.JSONDecodeError) as error:
            return self.sign_in_refused("register", OAuthError("invalid_redirect_uri", str(error)))
        self.sign_in_heard(
            "register", request, asked, ClientRegistration, client=registration.client_name,
            method=registration.token_endpoint_auth_method,
            callbacks=[uri.url.host for uri in registration.redirect_uris])
        client_id = OAuthClientId(secrets.token_urlsafe(16))
        registered, reply = registration.issued(client_id, int(time.time()))
        await asyncio.to_thread(
            self.store.update,
            lambda grants: DocumentChange.to(replace(
                grants,
                clients=grants.clients | {str(client_id): registered},
            )),
        )
        return web.json_response(FieldCodec.encode(reply), status=201)

    async def authorize(self, request: web.Request) -> web.Response:
        """A trusted browser proceeds; an unknown one needs its owner's one-use link."""
        try:
            query = FieldCodec.decode(
                AuthorizationQuery, declared(AuthorizationQuery, request.query)
            )
        except MalformedRecord as error:
            raise web.HTTPBadRequest(text=str(error)) from error
        code, approval = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        browser = request.cookies.get(TrustedBrowser.cookie_name, "")

        def decided(grants: ConnectorGrants) -> DocumentChange[ConnectorGrants, ConnectorGrants]:
            now = time.time()
            grants = grants.unexpired(now)
            try:
                client = grants.clients[query.client_id]
            except KeyError as error:
                raise web.HTTPBadRequest(text="Unknown client.") from error
            if not client.accepts_redirect(query.redirect_uri):
                raise web.HTTPBadRequest(text="The redirect URI is not registered for this client.")
            if grants.trusts(browser):
                return DocumentChange.to(grants.code_issued(query, code, now))
            return DocumentChange.to(grants.waiting(query, digest(approval), now))

        try:
            grants = await asyncio.to_thread(self.store.update, decided)
        except ApprovalQueueFull as refusal:
            raise web.HTTPTooManyRequests(
                text=str(refusal), headers={"Retry-After": str(CODE_SECONDS)}
            ) from refusal
        self.sign_in_heard(
            "authorize", request, request.query, AuthorizationQuery,
            client=grants.clients[query.client_id].name, callback=query.redirect_uri.url.host,
            answered="code" if grants.trusts(browser) else "approval page")
        if grants.trusts(browser):
            raise web.HTTPFound(
                query.redirect(code, self.issuer), headers={"Cache-Control": "no-store"}
            )
        path = request.app.router[self.approve.__name__].url_for(
            **FieldCodec.encode(ApprovalLink(query.request_id, approval))
        )
        notice = await asyncio.to_thread(
            ApprovalAudience.of(request).deliver,
            self, grants.clients[query.client_id].name, f"{self.issuer}{path}",
        )
        return web.Response(
            content_type="text/html",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            text=f"<!doctype html><title>Approve connector</title>{notice}",
        )

    def request_approval(self, client: str, link: str) -> None:
        """Only the durable human identity receives the bearer approval link."""
        with self.opened_wire() as comms:
            owner = comms.messaging.user_identity(Checkout(self.root))
            ApprovalSender.register(comms.registry)
            comms.messaging.send(
                ApprovalSender.sender, owner.name,
                f"Connector sign-in requested by {json.dumps(client)}. "
                f"Open the link and confirm only if you started this connection; it expires in "
                f"{CODE_SECONDS} seconds and remembers this browser.\n{link}",
                QuestionKind,
                origin=ApprovalSender.origin,
            )

    async def approve(self, request: web.Request) -> web.Response:
        """A preview is read-only; only the form's POST can establish browser trust."""
        link = FieldCodec.decode(ApprovalLink, dict(request.match_info))
        grants = await asyncio.to_thread(self.store.read)
        try:
            held = grants.require_approval(link.request_id, link.secret, time.time())
        except ApprovalRefused as refusal:
            raise web.HTTPBadRequest(text=str(refusal)) from refusal
        client = html.escape(grants.clients[held.query.client_id].name)
        return web.Response(
            content_type="text/html",
            headers={
                "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    f"default-src 'none'; form-action 'self' {held.query.redirect_uri.url}; "
                    "frame-ancestors 'none'; base-uri 'none'"
                ),
            },
            text=(f"<!doctype html><title>Approve connector</title><p>Connect {client}?</p>"
                  '<form method="post"><button type="submit">Approve and connect</button></form>'),
        )

    async def confirm(self, request: web.Request) -> web.Response:
        """Consume the owner's POST and establish browser trust in the same update."""
        link = FieldCodec.decode(ApprovalLink, dict(request.match_info))
        code, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)

        def consumed(grants: ConnectorGrants) -> DocumentChange[ConnectorGrants, AuthorizationQuery]:
            now = time.time()
            held = grants.require_approval(link.request_id, link.secret, now)
            return DocumentChange(replace(
                grants.unexpired(now).code_issued(held.query, code, now),
                trusted_browsers=grants.trusted_browsers | {digest(browser): TrustedBrowser(now)},
            ), held.query)

        try:
            approved = await asyncio.to_thread(self.store.update, consumed)
        except ApprovalRefused as refusal:
            raise web.HTTPBadRequest(text=str(refusal)) from refusal
        response = web.HTTPFound(
            approved.redirect(code, self.issuer),
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        response.set_cookie(
            TrustedBrowser.cookie_name, browser, max_age=TrustedBrowser.cookie_seconds,
            secure=True, httponly=True, samesite="Lax", path="/",
        )
        raise response

    async def token(self, request: web.Request) -> web.Response:
        form = dict(await request.post())
        header = request.headers.get("Authorization", "")
        try:
            if header.startswith("Basic "):
                # RFC 6749 2.3.1: a client holding a secret may send it in this header.
                basic = BasicAuth.decode(header)
                form |= {
                    "client_id": unquote(basic.login), "client_secret": unquote(basic.password)}
            grant = TokenGrant.received(form)
            exchanged = await asyncio.to_thread(self.store.update, grant.exchange)
        except ValueError as error:
            return self.sign_in_refused("token", OAuthError("invalid_request", str(error)))
        except OAuthError as refusal:
            return self.sign_in_refused("token", refusal)
        self.sign_in_heard(
            "token", request, form, type(grant), grant=grant.declared_name,
            secret_in="header" if header.startswith("Basic ") else "form")
        return web.json_response(
            FieldCodec.encode(exchanged), headers={"Cache-Control": "no-store"}
        )

    @staticmethod
    def sign_in_heard(
        step: str, request: web.Request, asked: Mapping[str, object], record: type,
        **said: object,
    ) -> None:
        """One line per sign-in step naming who asked and for what: the program calling, the
        client's name, its callback's host and the names of the parameters this server does
        not read. Never a value that is a secret, a code or a token."""
        ignored = sorted(
            set(asked) - set(declared(record, asked)) - {TokenGrant.family_discriminator})
        logging.info("Sign-in %s: %s", step, json.dumps(
            said | {"ignored": ignored, "agent": request.headers.get("User-Agent", "")}))

    @staticmethod
    def sign_in_refused(step: str, refusal: OAuthError) -> web.Response:
        logging.warning(
            "Sign-in %s refused (%s): %s", step, refusal.error, refusal.error_description)
        return refusal.response()

    async def sign_in_first(self, request: web.Request) -> web.Response:
        """A GET or HEAD of the MCP address: without a grant it is told where to sign in, as a
        POST is; with one, that this address takes POST."""
        await self.bearer_caller(request)
        raise web.HTTPMethodNotAllowed(request.method, ["POST"])

    async def short_sign_in_first(self, request: web.Request) -> web.Response:
        await self.bearer_caller(request, SHORT_MCP_PATH)
        raise web.HTTPMethodNotAllowed(request.method, ["POST"])

    @staticmethod
    def refused(data: object, error: McpError) -> web.Response:
        logging.warning("MCP request refused (%s): %s", type(error).__name__, error.message)
        return web.json_response(FieldCodec.encode(McpErrorReply.refusing(data, error)))

    def caller_for(self, token: str) -> ConnectorCaller:
        """Resolve the bearer and its root authority before reading any MCP message."""
        caller = self.store.caller_for(token)
        caller.require_root(self.root)
        return caller

    async def bearer_caller(self, request: web.Request, address: str = "") -> ConnectorCaller:
        """The request's bearer grant, or the OAuth challenge every route answers with,
        pointing at the metadata of the address that was asked."""
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        try:
            return await asyncio.to_thread(self.caller_for, token)
        except GrantRefusedError:
            raise web.HTTPUnauthorized(
                headers={
                    "WWW-Authenticate": (f'Bearer resource_metadata="{self.resource_metadata_url(address)}"')
                }
            )

    async def observe(self, request: web.Request) -> web.WebSocketResponse:
        """A UI grant's observation of its root, carried as declared records."""
        caller = await self.bearer_caller(request)
        try:
            caller.require_observation()
        except GrantRefusedError as error:
            raise web.HTTPForbidden(text=str(error))
        async with self.serving_viewer(
            request, OpenObservation, heartbeat=self.heartbeat_seconds,
        ) as viewer:
            await ObservationRelay(resolve_comms_route(self.root), self.helper_start).carry(viewer)
        return viewer

    @asynccontextmanager
    async def serving_viewer(
        self,
        request: web.Request,
        viewer_type: type[OpenViewer],
        *,
        heartbeat: float | None,
    ) -> AsyncIterator[web.WebSocketResponse]:
        """Every long-lived UI socket joins the connector's shutdown owner."""
        viewer = web.WebSocketResponse(
            heartbeat=heartbeat, max_msg_size=WEBSOCKET_MAX_MESSAGE_BYTES,
        )
        await viewer.prepare(request)
        opened = viewer_type(viewer=viewer, handler=request.task)
        self.open_viewers.append(opened)
        try:
            yield viewer
        finally:
            self.open_viewers.remove(opened)

    async def provider_login(self, request: web.Request) -> web.WebSocketResponse:
        """Only a writable, root-scoped UI may open Core's native login terminal."""
        caller = await self.bearer_caller(request)
        try:
            caller.require_provider_login()
        except GrantRefusedError as error:
            raise web.HTTPForbidden(text=str(error)) from error
        async with self.serving_viewer(request, OpenViewer, heartbeat=None) as viewer:
            try:
                await ProviderLoginSession.carry(
                    viewer, ConfigOptions.for_route(resolve_comms_route(self.root)),
                )
            except* ClientConnectionResetError:
                # A peer can close between an output read and its socket write.
                # The session's exit stack has already joined child retirement;
                # only that exact transport ending is normal disconnection.
                await viewer.close()
        return viewer

    async def mcp(self, request: web.Request) -> web.StreamResponse:
        return await self.answered(request, await self.bearer_caller(request))

    async def short_mcp(self, request: web.Request) -> web.StreamResponse:
        """The same protocol for the same grants, with the short tool list."""
        caller = await self.bearer_caller(request, SHORT_MCP_PATH)
        return await self.answered(request, caller.at_short_address())

    async def answered(
        self, request: web.Request, caller: ConnectorCaller) -> web.StreamResponse:
        try:
            data = await request.json()
        except json.JSONDecodeError as error:
            return self.refused(None, ParseError(str(error)))
        try:
            message = McpMessage.received(data)
        except UnknownFamilyMember as error:
            return self.refused(data, MethodNotFoundError(str(error)))
        except MalformedRecord as error:
            return self.refused(data, InvalidRequestError(str(error)))
        started = time.monotonic()
        response = await message.answer(self, caller, request)
        logging.info("MCP %s answered in %.3fs", message.log_name, time.monotonic() - started)
        return response


class ObservationRelay:
    """One remote viewer's observation process. Its frames pass through unopened: the
    service end decodes each one as a declared record and refuses anything else."""

    def __init__(self, route: CommsRoute, start: HelperStart) -> None:
        relay, service = socket.socketpair()
        with service:
            self.process = start.context().Process(
                target=serve_encoded, args=(route, service), daemon=False,
                name="agent-comms-remote-observation")
            self.process.start()
        self.connection = RelayConnection(relay.detach())

    async def carry(self, viewer: web.WebSocketResponse) -> None:
        """Relay frames both ways until either side ends, then close the service's connection,
        which ends it, and retire the process."""
        try:
            await relay_frames(self.connection, viewer)
        finally:
            self.connection.close()
            await asyncio.to_thread(self.retire)

    exit_seconds: ClassVar[float] = 5

    def retire(self) -> None:
        """The service exits once its connection closes; one that has not is hung, and is
        killed so no observation process outlives its viewer."""
        self.process.join(self.exit_seconds)
        if self.process.is_alive():
            self.process.kill()
            self.process.join()
