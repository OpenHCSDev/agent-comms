"""Session-owned endpoint and replaceable Monitor readers."""

from __future__ import annotations

from agent_comms.storage.private_path import PrivateSocketRole

import asyncio
import io
import os
import socket
import struct
import sys
import traceback
from abc import abstractmethod
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import get_original_bases
from typing import (
    TYPE_CHECKING,
    Annotated,
    BinaryIO,
    ClassVar,
    NoReturn,
    Self,
    get_args,
    get_origin,
)

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.fd_readiness import ready
from agent_comms.cli_bridges.session_watch import (
    HeldClaim,
    SessionConnectionClosed,
    SessionRefusedError,
    SessionRequestTimeout,
    WatchClaim,
    WatchRecord,
)
from agent_comms.coordination.errors import CoordinationError
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.installer.runtime_wire import CrossesRuntimes
from python_introspect.nominal.field_codec import FieldCodec, PathText
from agent_comms_hooks.board import SessionWire
from agent_comms_hooks.watch import SessionFailure

if TYPE_CHECKING:
    from agent_comms.cli_bridges.shared import MonitorService, Serve


class BridgeExit:
    """Normal retirement has no successor runtime."""

    def keeping(self, held: HeldClaim) -> BridgeExit:
        """Without a successor the claim ends with this process."""
        return self

    def finish(self, operation: Serve, record: WatchRecord) -> None:
        pass


@dataclass
class BridgeReplacement(BridgeExit):
    """An install asked for a successor; the claim is not yet kept for it."""

    peer: socket.socket

    def keeping(self, held: HeldClaim) -> ClaimedReplacement:
        return ClaimedReplacement(self.peer, held.inheritable())


@dataclass
class ClaimedReplacement(BridgeReplacement):
    """Keep the owner-launched process and its session claim, not its old bus resources,
    through install. The claim's locked description passes to the successor through exec,
    so no session hook ever sees the claim lapse and launches a second bridge."""

    claim: int

    @staticmethod
    def left_stopped(why: str) -> None:
        print(f"Session bridge {why}; left stopped", file=sys.stderr)

    def finish(self, operation: Serve, record: WatchRecord) -> None:
        self.peer.setblocking(True)
        try:
            with self.peer, self.peer.makefile("rwb", buffering=0) as stream:
                announcement = FieldCodec.compact(FieldCodec.encode(SessionReady()))
                stream.write((announcement + "\n").encode())
                while operation.owner.alive():
                    if ready(self.peer.fileno(), 1):
                        break
                else:
                    self.left_stopped(f"owner {operation.owner.pid} exited")
                    return
                self.peer.settimeout(30)
                raw = stream.readline(4096)
                if not raw:
                    raise ConnectionResetError("Installer closed before selecting a runtime")
                runtime = FieldCodec.decode(LaunchRuntime, FieldCodec.parse(raw.decode()))
        except ConnectionError:
            # A broken pipe or EOF means the installer died. Never select a fallback runtime.
            self.left_stopped("installer gone before ready")
            return
        if not operation.owner.alive():
            self.left_stopped(f"owner {operation.owner.pid} exited")
            return
        operation.owner.require_alive()
        runtime.require_available()
        command = operation.successor(self.claim).command(record, runtime)
        os.execve(command[0], command, runtime.environment(os.environ))


@dataclass
class MonitorPeer:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter

    def process(self) -> ProcessIdentity:
        """The process on the other end of this Unix socket, as the kernel reports it."""
        pid, _uid, _gid = struct.unpack("3i", self.writer.get_extra_info("socket").getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        return ProcessIdentity.capture(pid)

    async def read(self) -> bytes:
        """One request line, including tool inputs larger than StreamReader's buffer.

        The stream limit is a buffering threshold, not a hook-payload limit. Letting
        LimitOverrunError escape would tear down the resident bridge's TaskGroup.
        """
        chunks: list[bytes] = []
        async with asyncio.timeout(SessionRequest.reply_timeout):
            while True:
                try:
                    chunks.append(await self.reader.readuntil(b"\n"))
                    return b"".join(chunks)
                except asyncio.LimitOverrunError as partial:
                    chunks.append(await self.reader.readexactly(partial.consumed))
                except asyncio.IncompleteReadError as ended:
                    chunks.append(ended.partial)
                    return b"".join(chunks)

    async def write(self, line: str) -> None:
        try:
            self.writer.write((line + "\n").encode())
            await self.writer.drain()
        except (BrokenPipeError, ConnectionResetError):
            # A failed output half cannot keep the attachment's input read alive.
            # Closing wakes that read; its existing finally releases the reader slot.
            self.writer.close()
            raise

    async def close(self) -> None:
        self.writer.close()
        await self.writer.wait_closed()


@dataclass(frozen=True)
class SessionReply(SessionWire, DeclaredFamily, affix="", discovery_package="agent_comms.cli_bridges.hook_requests"):

    def require(self) -> Self:
        """A successful reply keeps its declared type; a refusal never returns."""
        return self

    async def publish(self, peer: MonitorPeer) -> None:
        await peer.write(FieldCodec.compact(FieldCodec.encode(self)))

    def end_session(self, service: MonitorService) -> None:
        """A refusal cannot stop the service."""

    def pause_session(self, service: MonitorService, peer: MonitorPeer,
                      process: ProcessIdentity) -> SessionReply:
        return self


@dataclass(frozen=True)
class SessionReady(SessionReply, declared_name='ready'):

    def end_session(self, service: MonitorService) -> None:
        asyncio.get_running_loop().call_soon(service.stop)

    def pause_session(self, service: MonitorService, peer: MonitorPeer,
                      process: ProcessIdentity) -> SessionReply:
        if process != ProcessIdentity.capture(os.getpid()):
            return SessionRefused(error='This is a different bridge process incarnation')
        service.bridge.retirement = BridgeReplacement(peer.writer.get_extra_info('socket').dup())
        self.end_session(service)
        return PeerGone()


@dataclass(frozen=True)
class SessionInformation(SessionReply, declared_name='information'):
    owner: ProcessIdentity
    process: ProcessIdentity
    runtime: LaunchRuntime
    transcript: Annotated[Path, PathText]


@dataclass(frozen=True)
class SessionRefused(SessionReply, declared_name='refused'):
    error: str

    def require(self) -> NoReturn:
        raise SessionRefusedError(self.error)


@dataclass(frozen=True)
class RequestFailure:
    """A failed request keeps its exception until it reports a refused wire reply."""

    error: Exception

    def reply(self, log: Callable[[str], None]) -> SessionRefused:
        failure = "".join(traceback.format_exception(self.error))
        log(f"Session request failed:\n{failure}")
        return SessionRefused(error=failure)


@dataclass(frozen=True)
class PeerGone(SessionReply, declared_name='gone'):

    async def publish(self, peer: MonitorPeer) -> None:
        """The stream already ended; there is no reply to send."""


@dataclass(frozen=True)
class SessionRequest[Reply: SessionReply](SessionWire, DeclaredFamily, affix="", discovery_package="agent_comms.cli_bridges.hook_requests"):
    reply_timeout: ClassVar[float] = 30

    @classmethod
    def reply_type(cls) -> type[Reply]:
        return cls.declared_argument(SessionRequest)

    @classmethod
    def declared_argument(cls, family: type) -> type:
        """A request capability derives its payload from its generic declaration."""
        return next(
            get_args(base)[0]
            for owner in cls.__mro__
            for base in get_original_bases(owner)
            if get_origin(base) is family
        )

    @classmethod
    def from_wire_line(cls, raw: bytes) -> Self:
        """The request boundary parses and constructs off the session event loop."""
        return FieldCodec.decode(cls, FieldCodec.parse(raw))

    def line(self) -> str:
        return FieldCodec.compact(FieldCodec.encode(self))

    @contextmanager
    def _exchange_errors(self) -> Iterator[None]:
        try:
            yield
        except TimeoutError as error:
            raise SessionRequestTimeout(
                f'Session {self.declared_name} request timed out after '
                f'{self.reply_timeout:g} seconds') from error
        except (BrokenPipeError, ConnectionResetError) as error:
            raise SessionConnectionClosed(
                f'Session {self.declared_name} connection closed before completing its reply') from error

    @contextmanager
    def connection(self, endpoint: Path) -> Iterator[socket.socket]:
        with self._exchange_errors(), socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(self.reply_timeout)
            with PrivateSocketRole.address(endpoint) as address:
                peer.connect(str(address))
            peer.sendall((self.line() + "\n").encode())
            yield peer

    @asynccontextmanager
    async def replying(self, endpoint: Path, resources: AsyncExitStack) -> AsyncIterator[MonitorPeer]:
        """Connect, reply and the caller's startup share this request's one budget."""
        with self._exchange_errors():
            async with asyncio.timeout(self.reply_timeout):
                with PrivateSocketRole.address(endpoint) as address:
                    reader, writer = await asyncio.open_unix_connection(str(address))
                peer = MonitorPeer(reader, writer)
                resources.push_async_callback(peer.close)
                await peer.write(self.line())
                self.read_reply(io.BytesIO(await reader.readline()))
                yield peer

    def exchange(self, endpoint: Path) -> Reply:
        with self.connection(endpoint) as peer, peer.makefile("rb") as stream:
            return self.read_reply(stream)

    def read_reply(self, stream: BinaryIO) -> Reply:
        """The bridge's one answer line; a socket closed before it is no answer at all."""
        with self._exchange_errors():
            raw = stream.readline()
        if not raw:
            raise SessionConnectionClosed('Session bridge closed before replying')
        reply = FieldCodec.decode(self.reply_type() | SessionRefused, FieldCodec.parse(raw))
        return reply.require()

    @abstractmethod
    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply: ...


@dataclass(frozen=True)
class MonitorStream(SessionRequest[SessionReady], declared_name=None):
    """A request whose reply opens a Monitor reader's live stream."""

    async def lines(self, endpoint: Path) -> AsyncIterator[bytes]:
        """Bound the acknowledgement and startup probe, not the established live stream."""
        async with AsyncExitStack() as resources:
            async with self.replying(endpoint, resources) as peer:
                first = await peer.reader.readline()
                if not first:
                    raise SessionConnectionClosed('Session bridge closed before its Monitor startup probe')
            yield first
            async for line in peer.reader:
                yield line


@dataclass(frozen=True)
class AttachMonitor(CrossesRuntimes, MonitorStream, declared_name='attach'):

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        return await service.bridge.reader.attach(service.bridge, peer)


@dataclass(frozen=True)
class AttachForkMonitor(MonitorStream, declared_name='attach-fork'):
    """A subagent's own Monitor on its session's bridge: its messages, confirmed by its own
    transcript. Only a subagent the bridge follows has a route to attach to."""

    fork: str

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        route = service.bridge.fork_route(self.fork)
        return await route.reader.attach(route, peer)


@dataclass(frozen=True)
class VerifySession(CrossesRuntimes, SessionRequest[SessionReady], declared_name='verify'):
    owner: ProcessIdentity

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        if self.owner != service.owner or not service.owner.alive():
            return SessionRefused(error="This bridge belongs to a different or exited Claude process incarnation")
        return SessionReady()


@dataclass(frozen=True)
class InspectSession(CrossesRuntimes, SessionRequest[SessionInformation], declared_name='inspect'):

    def information(self, endpoint: Path) -> SessionInformation:
        return self.exchange(endpoint)

    def awaited(
        self, claim: WatchClaim, swapping: Callable[[WatchClaim], None],
    ) -> SessionInformation:
        """An install swaps the endpoint; the claim's state says whether an absent socket is
        that gap or gone."""
        named = False
        while True:
            try:
                return self.information(claim.socket_path)
            except (FileNotFoundError, ConnectionRefusedError) as absent:
                state = claim.state()
                named = named or state.name_wait(lambda: swapping(claim))
                state.await_socket(claim, absent)

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        return SessionInformation(
            owner=service.owner, process=ProcessIdentity.capture(os.getpid()),
            runtime=LaunchRuntime.running(),
            transcript=service.bridge.options.operation.transcript_source(),
        )


@dataclass(frozen=True)
class PauseSession(VerifySession, declared_name='pause'):
    process: ProcessIdentity

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        reply = await super().handle(service, peer)
        # The replacement acknowledges only after all bus tasks, locks and DBs close.
        return reply.pause_session(service, peer, self.process)


@dataclass(frozen=True)
class EndSession(VerifySession, declared_name='end'):

    async def handle(self, service: MonitorService, peer: MonitorPeer) -> SessionReply:
        reply = await super().handle(service, peer)
        reply.end_session(service)
        return reply


BRIDGE_FAILURES: tuple[type[Exception], ...] = (OSError, ValueError, CoordinationError)
"""What the bus, its files and its wire can raise into a bridge: the failures a bridge reports.
Anything else is a defect in the bridge's own code and crashes it loudly."""


async def relaunched(claim: WatchClaim, relaunch: Callable[[], None]) -> bool:
    """Whether the claim's state took this reader's relaunch. A bridge that cannot start is the
    outage the reader then announces, naming its log; it is not retried."""
    try:
        return await asyncio.to_thread(claim.state().rearm, relaunch)
    except SessionFailure as error:
        failure: Exception = error
    except BRIDGE_FAILURES as error:
        failure = error
    print(f'Session bridge relaunch failed: {failure}', file=sys.stderr, flush=True)
    return False


async def read_monitor(
    claim: WatchClaim, announce: Callable[[WatchClaim], None],
    swapping: Callable[[WatchClaim], None],
    relaunch: Callable[[WatchClaim, SessionInformation], None],
) -> None:
    """Holds the reader claim and relays the bridge's lines. A bridge killed from under the
    session comes back through its claim. Only a kill leaves its socket file behind: a bridge
    that stopped on its own removed it and stays stopped, loudly. Only a bridge that then
    delivered something earns another relaunch, so one dying on start cannot loop."""
    session = await asyncio.to_thread(InspectSession().awaited, claim, swapping)
    announced = False
    delivering = True
    with claim.reader_held():
        while session.owner.alive():
            try:
                current = await asyncio.to_thread(InspectSession().information, claim.socket_path)
                if current.owner != session.owner:
                    raise ValueError('The session bridge now belongs to a different owner')
                announced = False
                probed = False
                async for line in AttachMonitor().lines(claim.socket_path):
                    sys.stdout.write(line.decode())
                    sys.stdout.flush()
                    delivering = delivering or probed
                    probed = True
            except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError):
                # Retirement drops the old connection; the same owner can publish a
                # fresh endpoint, and this reader keeps its lease for it. A stopped
                # bridge is still an outage, so the claim's state decides whether to say so.
                if (delivering and claim.socket_path.exists()
                        and await relaunched(claim, partial(relaunch, claim, session))):
                    delivering = False
                    continue
                announced = announced or claim.state().announce_absence(
                    lambda: announce(claim))
            await asyncio.sleep(.05)
