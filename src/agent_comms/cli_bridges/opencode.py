"""OpenCode sessions held by a running OpenCode server, and the bridge that follows one."""
from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from itertools import chain
from pathlib import Path
from typing import AsyncIterator, ClassVar, Self
from urllib.parse import quote, urlsplit

import aiohttp

from agent_comms.cli_bridges.delivery_outcome import Outcome, PersistedOutcome
from agent_comms.cli_bridges.history import HarnessAddress, OnlineHistory, OpenCodeHistory
from agent_comms.cli_bridges.opencode_parts import SavedMessage, UserMessage
from agent_comms.cli_bridges.opencode_protocol import (
    MESSAGES,
    SESSION_STATUSES,
    Connected,
    IdleStatus,
    OpenCodeAsk,
    OpenCodeEvent,
    OpenCodeQuestions,
    OpenCodeReply,
    OpenCodeStream,
    Prompt,
    SavedInput,
    Session,
    TextInput,
    Toast,
)
from agent_comms.cli_bridges.runtime_updates import RuntimeUpdate
from agent_comms.cli_bridges.session_watch import WatchClaim
from agent_comms.cli_bridges.shared import (
    BridgeArguments,
    CliBridge,
    DirectDeliveryBridge,
    GivenBinding,
    GivenThread,
    Options,
    SessionBinding,
    SuppliedSession,
    TranscriptBridge,
    Watch,
    run_bridge,
)
from agent_comms.comms import wire
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.installer.active_route import ActiveRoute
from agent_comms.messaging.messages import Message
from agent_comms.messaging.send_result import SendResult
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.registry.threads import Thread
from agent_comms.transport.asked_questions import AskedQuestions


async def event_payloads(response: aiohttp.ClientResponse) -> AsyncIterator[str]:
    """Decode SSE framing across arbitrary HTTP chunks, without a line-size cap."""
    pending = b''
    data: list[bytes] = []
    async for chunk in response.content.iter_any():
        pending += chunk
        while b'\n' in pending:
            line, pending = pending.split(b'\n', 1)
            line = line.removesuffix(b'\r')
            if not line:
                if data:
                    yield b'\n'.join(data).decode('utf-8')
                    data.clear()
                continue
            field, separator, value = line.partition(b':')
            if field == b'data':
                data.append(value.removeprefix(b' ') if separator else b'')
    raise ConnectionError('OpenCode event stream ended')


@dataclass
class OpenCodeOptions(Options):
    server: str
    directory: Path


@dataclass(frozen=True)
class LoopbackListener:
    """The process listening on a loopback server's port: the OpenCode session a bridge talks
    to, found from the address every command already gives, so no command needs its pid."""

    port: int
    tables: ClassVar[tuple[Path, ...]] = (Path('/proc/net/tcp'), Path('/proc/net/tcp6'))
    listening: ClassVar[str] = '0A'

    @classmethod
    def serving(cls, server: str) -> LoopbackListener:
        port = urlsplit(server).port
        if port is None:
            raise ValueError(f'OpenCode server address names no port: {server!r}')
        return cls(port)

    def sockets(self) -> frozenset[str]:
        """The inodes of this port's listening sockets."""
        return frozenset(
            columns[9] for table in self.tables if table.exists()
            for columns in (line.split() for line in table.read_text().splitlines()[1:])
            if int(columns[1].rsplit(':', 1)[1], 16) == self.port and columns[3] == self.listening)

    def process(self) -> ProcessIdentity:
        links = {f'socket:[{inode}]' for inode in self.sockets()}
        for descriptors in Path('/proc').glob('[0-9]*/fd'):
            try:
                if any(os.readlink(entry) in links for entry in descriptors.iterdir()):
                    return ProcessIdentity.capture(int(descriptors.parent.name))
            except OSError:
                continue  # Another user's process, or one that exited while read.
        raise ProcessLookupError(f'No process here listens on port {self.port}')


@dataclass(frozen=True)
class AttachedBinding(GivenBinding):
    """The selected native session supplies its bus name unless one was given: the thread it is
    already enrolled to, else the picked thread whose tmux session this process runs in while
    nothing reads that thread, else its own `opencode-<session>`. A session enrolled to a
    picked thread is that thread's only inside its tmux session, so reopened elsewhere it is
    its own again."""

    @staticmethod
    def bus_thread(threads: Mapping[str, Thread], read: Collection[str], session: str,
                   enrolled: Iterable[str], pid: int) -> str:
        own = (name for name in enrolled
               if name in threads and threads[name].model.holds_session(name, pid, name in read))
        picked = (name for name, thread in threads.items()
                  if thread.model.takes_session(name, pid, name in read))
        return next(chain(own, picked), f'opencode-{session}')

    @classmethod
    def from_arguments(cls, arguments: BridgeArguments, bridge: type[CliBridge]) -> Self:
        session = arguments.binding_session.session
        snapshot = wire(arguments.root).registry.snapshot()
        arguments.binding_thread = GivenThread(cls.bus_thread(
            snapshot.threads, frozenset(snapshot.claimed_readers(snapshot.threads)), session,
            (record.bus for record in WatchClaim(session).bindings()),
            LoopbackListener.serving(arguments.server).process().pid))
        return super().from_arguments(arguments, bridge)


class OpenCodeConnection:
    """HTTP input and its persistence confirmation share the same event stream."""

    def __init__(self, http: aiohttp.ClientSession, session: Session) -> None:
        self.http = http
        self.info = session
        self.session = session.id
        self.path = '/session/' + quote(session.id, safe='')

    @classmethod
    @asynccontextmanager
    async def open(cls, server: str, directory: Path, session: str) -> AsyncIterator[OpenCodeConnection]:
        password = os.environ.get('OPENCODE_SERVER_PASSWORD')
        auth = (aiohttp.BasicAuth(os.environ.get('OPENCODE_SERVER_USERNAME', 'opencode'), password)
                if password is not None else None)
        async with aiohttp.ClientSession(
            base_url=server.rstrip('/'), auth=auth,
            headers={'x-opencode-directory': str(directory.resolve())},
            timeout=aiohttp.ClientTimeout(total=30), raise_for_status=True,
        ) as http:
            async with http.get('/session/' + quote(session, safe='')) as response:
                actual = Session.model_validate_json(await response.read())
            if actual.id != session or Path(actual.directory).resolve() != directory.resolve():
                raise ValueError('OpenCode returned a different session or working directory')
            yield cls(http, actual)

    async def saved_input(self, opencode_message_id: str) -> UserMessage:
        async with self.http.get(
            self.path + '/message/' + quote(opencode_message_id, safe='')
        ) as response:
            saved = SavedInput.model_validate_json(await response.read())
        if saved.info.id != opencode_message_id or saved.info.sessionID != self.session:
            raise ValueError('OpenCode returned a different saved message')
        return saved.info

    async def message(self, opencode_message_id: str) -> SavedMessage:
        async with self.http.get(
            self.path + '/message/' + quote(opencode_message_id, safe='')
        ) as response:
            saved = SavedMessage.model_validate_json(await response.read())
        if saved.info.id != opencode_message_id or saved.info.sessionID != self.session:
            raise ValueError('OpenCode returned a different saved message')
        return saved

    async def messages(self, query: dict[str, str]) -> list[SavedMessage]:
        async with self.http.get(self.path + '/message', params=query) as history:
            return MESSAGES.validate_json(await history.read())

    async def status(self) -> RuntimeUpdate:
        async with self.http.get('/session/status') as status_response:
            statuses = SESSION_STATUSES.validate_json(await status_response.read())
        # OpenCode omits idle sessions from its status map.
        return (statuses[self.session] if self.session in statuses else IdleStatus()).publication()

    async def deliver(self, text: str) -> UserMessage:
        async with asyncio.timeout(30):
            async with self.http.get('/event') as response:
                payloads = event_payloads(response)
                # OpenCode emits this after subscribing, before any prompt is sent.
                Connected.model_validate_json(await anext(payloads))
                prompt = Prompt(parts=(TextInput(text=text),))
                async with self.http.post(
                    self.path + '/prompt_async', data=prompt.model_dump_json(),
                    headers={'Content-Type': 'application/json'},
                ) as submitted:
                    await submitted.read()
                async for payload in payloads:
                    saved = await OpenCodeEvent.decode(payload).saved_input(self, text)
                    if saved is not None:
                        return saved
        raise ConnectionError('OpenCode ended input confirmation without a saved message')

    async def post(self, reply: OpenCodeReply) -> None:
        """Post a reply OpenCode's request is waiting for; no reply posts nothing."""
        match reply.posted():
            case (path, body):
                async with self.http.post(path, json=body) as response:
                    response.raise_for_status()

    async def toast(self, toast: Toast) -> None:
        async with self.http.post(
            '/tui/show-toast', data=toast.model_dump_json(),
            headers={'Content-Type': 'application/json'},
        ) as response:
            await response.read()


@dataclass(eq=False, repr=False)
class OpenCodeServer(OpenCodeHistory, OnlineHistory):
    """A session the running OpenCode server holds, read through its message list."""

    query: ClassVar[dict[str, str]] = {}

    session: str
    server: str
    directory: Path

    @classmethod
    def connected(cls, thread: str, address: HarnessAddress, directory: Path) -> Self:
        return cls(
            thread, address.require('Reading a running OpenCode session needs its server address.'),
            directory)

    def connection(self) -> AsyncIterator[OpenCodeConnection]:
        return OpenCodeConnection.open(self.server, self.directory, self.session)

    async def history(self) -> AsyncIterator[RuntimeUpdate]:
        async with self.connection() as connection:
            async for update in self.seen(connection, OpenCodeStream(connection)):
                yield update

    async def seen(self, connection: OpenCodeConnection, stream: OpenCodeStream) -> AsyncIterator[RuntimeUpdate]:
        messages = await connection.messages(self.query)
        stream.know(messages)
        for update in self.saved(connection.info, messages):
            yield update
        yield await connection.status()


@dataclass(eq=False)
class QuestionsOnBus(OpenCodeQuestions):
    """Puts OpenCode's requests to the person on the bus and posts the answer back, for one
    event stream. Each request waits in its own task, kept under OpenCode's request id, so the
    stream keeps reading and OpenCode settling a request ends exactly that wait. The waits end
    with the stream: a reconnect starts a new one, and nothing waits on a dead connection."""

    connection: OpenCodeConnection
    questions: AskedQuestions
    thread: Callable[[], ThreadIncarnation]
    failed: Callable[[str], Awaitable[None]]
    waiting: dict[str, asyncio.Task[None]] = field(default_factory=dict)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        pending = tuple(self.waiting.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    def ask(self, request: OpenCodeAsk) -> None:
        task = asyncio.create_task(self.answered(request))
        self.waiting[request.id] = task
        task.add_done_callback(lambda _: self.waiting.pop(request.id, None))

    def withdraw(self, request_id: str) -> None:
        if (task := self.waiting.get(request_id)) is not None:
            task.cancel()

    async def answered(self, request: OpenCodeAsk) -> None:
        try:
            recorded = asyncio.ensure_future(asyncio.to_thread(
                self.questions.ask, self.thread(), request.call(), request.question(),
                ProcessIdentity.current()))
            try:
                answer = await asyncio.to_thread(self.questions.await_answer, await asyncio.shield(recorded))
            except asyncio.CancelledError:
                # Settled in OpenCode or the stream ended, maybe before the question was even
                # stored: it goes once it is, and its waiting thread wakes to the withdrawal.
                await asyncio.to_thread(self.questions.withdraw, await recorded)
                raise
            await self.connection.post(answer.answer(request))
        except Exception as error:
            await self.failed(f"OpenCode's {request.kind} request {request.id} got no answer from the bus: {error!r}")


class OpenCodeBridge(OpenCodeServer, DirectDeliveryBridge[OpenCodeOptions]):
    state_directory = Path('.local/state/opencode-comms-inbox')
    query = {'limit': '20'}  # A restarted bridge publishes again only the newest messages.

    def __init__(self, options: OpenCodeOptions, address: SessionBinding, db: sqlite3.Connection) -> None:
        TranscriptBridge.__init__(self, options, address, db)
        OpenCodeServer.__init__(self, address.thread, options.server, options.directory)

    @classmethod
    def add_arguments(cls, parser: argparse.ArgumentParser) -> None:
        parser.add_argument('--server', required=True, help='HTTP address of the running OpenCode TUI/server')
        parser.add_argument('--directory', type=Path, required=True, help='OpenCode session working directory')

    def session_process(self) -> ProcessIdentity:
        return LoopbackListener.serving(self.options.server).process()

    async def session_worktree(self) -> Checkout:
        return Checkout(self.options.directory)

    async def transcript(self) -> AsyncIterator[RuntimeUpdate]:
        async with self.connection() as connection:
            # Subscribe before taking snapshots; the HTTP stream retains the overlap.
            # Finished identities prevent buffered parts reopening a finished draft.
            async with connection.http.get('/event', timeout=aiohttp.ClientTimeout(total=None)) as response:
                payloads = event_payloads(response)
                Connected.model_validate_json(await anext(payloads))
                async with QuestionsOnBus(connection, AskedQuestions(self.comms),
                                          partial(self.binding.recipient, self.comms),
                                          self.report_failure) as questions:
                    stream = OpenCodeStream(connection, questions)
                    async for update in self.seen(connection, stream):
                        yield update
                    async for payload in payloads:
                        for update in await OpenCodeEvent.decode(payload).receive(stream):
                            yield update

    async def deliver(self, message: Message) -> type[Outcome]:
        async with self.connection() as connection:
            frame = self.incoming_frame(message, await self.files_of(message))
            await connection.deliver(frame.text)
        return PersistedOutcome

    async def show_sent(self, result: SendResult) -> None:
        async with self.connection() as connection:
            await connection.toast(Toast(message=self.sent_text(result), variant='success'))

    async def report_failure(self, text: str) -> None:
        await super().report_failure(text)
        async with self.connection() as connection:
            await connection.toast(Toast(message=text, variant='error'))


@dataclass(frozen=True)
class Attach(Watch[OpenCodeBridge]):
    """The selected native session owns its Core thread and bridge child."""

    help = "Attach the running OpenCode session to its bus thread and deliver to it"
    binding_session = SuppliedSession
    binding_request = AttachedBinding

    @classmethod
    def from_arguments(cls, arguments: argparse.Namespace) -> Self:
        # The plugin that starts this has no root to pass; a process's root never comes from its
        # environment, so a bare attach reads the installation's published bus.
        arguments.root = str(vars(arguments).get('root') or ActiveRoute.published_launch().path)
        return super().from_arguments(arguments)


def main() -> None:
    run_bridge(OpenCodeBridge, OpenCodeOptions.parse(
        __doc__, OpenCodeBridge.state_path(), OpenCodeBridge))

