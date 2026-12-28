"""Codex sessions held by a running app-server, and the bridge that follows one."""
from __future__ import annotations

import argparse
import asyncio
import os
import socket
import sqlite3
import struct
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import AsyncIterator, ClassVar, Self

import aiohttp

from agent_comms.cli_bridges.codex_connection import CodexConnection
from agent_comms.cli_bridges.goal_semantics import CodexGoalHarness
from agent_comms.cli_bridges.codex_protocol import (
    BusInput,
    CodexDraining,
    ContextInputMonitor,
    DisplayOutput,
    InterruptTurn,
    ItemsList,
    ItemsPage,
    ItemStream,
    LatestTurn,
    LatestTurnPage,
    ResumedThread,
    ResumeThread,
    ThreadStatus,
    ToolOutput,
)
from agent_comms.cli_bridges.delivery_outcome import (
    AcceptedOutcome,
    Outcome,
    UnconfirmedOutcome,
)
from agent_comms.cli_bridges.harness_delivery_states import SentInputMonitor
from agent_comms.context_segments.watcher import WatcherRole
from agent_comms.execution.cli_turn import InterruptibleCliTurn
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.runtime_info import AgentRuntimeInfo
from agent_comms.execution.imported_messages import ImportLimits
from agent_comms.execution.importing import ImportBuffer, ImportSnapshot
from agent_comms.execution.runtime_info_source import RuntimeInfoProjection
from agent_comms.execution.turn_context import ContextSegment, RetainedInstructions
from agent_comms.cli_bridges.harness_questions import QuestionsOnBus
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.transport.asked_questions import AskedQuestions
from agent_comms.cli_bridges.history import CodexHistory, HarnessAddress, TurnControl
from agent_comms.cli_bridges.runtime_updates import (
    EarlierItems,
    EarlierPublishedPage,
    OfferedToolsObserved,
    PublishedPage,
    RuntimeUpdate,
    SessionFacts,
    ThreadOutput,
    TurnStarted,
)
from agent_comms.cli_bridges.session_watch import WatchClaim, WatchRecord
from agent_comms.cli_bridges.shared import (
    Operation,
    Options,
    SessionBinding,
    SuppliedSession,
    DirectDeliveryBridge,
    TranscriptBridge,
    Watch,
    run_bridge,
)
from agent_comms.execution.turn_item import NativeTurnId
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.host_services.codex_inbox import CodexInboxService
from agent_comms.messaging.messages import Message
from agent_comms.messaging.send_result import SendResult
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_identity import UnreportedTools


@dataclass(frozen=True)
class CliTurnObservation(RuntimeInfoProjection[AgentRuntimeInfo]):
    owner: ThreadLookup
    started: InterruptibleTurnStarted

    def project_runtime_info(self, current: AgentRuntimeInfo) -> AgentRuntimeInfo:
        if not current.cli_session:
            raise ValueError("The bridge reported a turn before identifying its session.")
        return replace(current, cli_turn=InterruptibleCliTurn(
            self.owner, ProcessIdentity.current(), current.cli_session, self.started.address,
            self.started.turn_id, current.timestamp,
        ))


@dataclass(frozen=True, kw_only=True)
class InterruptibleTurnStarted(TurnStarted):
    address: str
    turn_id: NativeTurnId

    def publish(self, output: ThreadOutput) -> None:
        output.agents.observe_runtime_info(
            output.activity_thread, CliTurnObservation(output.transcript.lookup, self),
        )
        super().publish(output)


@dataclass
class CodexOptions(Options):
    socket: str


class CodexAppServer(CodexHistory, TurnControl):
    """A thread the running Codex app-server can resume, read through its item list."""

    def __init__(self, thread: str, socket: str) -> None:
        self.thread = thread
        self.socket = socket

    @classmethod
    def connected(cls, thread: str, address: HarnessAddress, directory: Path) -> Self:
        return cls(thread, address.otherwise(str(CodexConnection.CONTROL_SOCKET)))

    async def history(self) -> AsyncIterator[RuntimeUpdate]:
        async with CodexConnection.open(self.socket) as codex:
            async for update in self.seen(codex):
                yield update

    def portable(self, limits: ImportLimits) -> ImportSnapshot:
        """Read bounded source pages, including inputs hidden from the live bus view."""
        async def collect() -> ImportSnapshot:
            history = ImportBuffer(limits)
            async with CodexConnection.open(self.socket) as codex:
                resumed = ResumedThread.model_validate(await codex.call(ResumeThread(threadId=self.thread)))
                SessionFacts(source_id=self.thread, project=resumed.thread.cwd).add_to(history)
                pending = (ItemsList(threadId=self.thread),)
                retaining = True
                while pending:
                    request, = pending
                    source = ItemsPage.model_validate(await codex.call(request))
                    page = source.publication()
                    chunk = ImportBuffer(limits)
                    source.import_to(chunk)
                    if retaining:
                        retaining = history.add_older_messages(tuple(chunk.messages))
                    history.latest_request = history.latest_request or chunk.latest_request
                    if not retaining and history.latest_request:
                        break
                    pending = tuple(ItemsList(threadId=self.thread, cursor=cursor)
                                    for cursor in page.earlier.cursors())
            return history.snapshot(self.harness)

        return asyncio.run(collect())

    async def interrupt(self, turn_id: NativeTurnId) -> None:
        # The transcript socket already has a reader. A separate RPC keeps its
        # replies out of that stream and never resumes or starts a session.
        async with CodexConnection.open(self.socket) as codex:
            await codex.call(InterruptTurn(threadId=self.thread, turnId=turn_id))

    async def entries(self, codex: CodexConnection) -> PublishedPage:
        """Only the newest page; the pager requests an earlier page when it reaches it."""
        return ItemsPage.model_validate(await codex.call(ItemsList(threadId=self.thread))).publication()

    def seen(self, codex: CodexConnection) -> AsyncIterator[RuntimeUpdate]:
        return self.opening(codex, ItemStream(self.thread))

    async def opening(self, codex: CodexConnection, stream: ItemStream) -> AsyncIterator[RuntimeUpdate]:
        resumed = ResumedThread.model_validate(await codex.call(ResumeThread(threadId=self.thread)))
        yield SessionFacts(source_id=self.thread, project=resumed.thread.cwd)
        yield OfferedToolsObserved(UnreportedTools(codex.initialized.userAgent))
        # Only completed snapshots. An active item's deltas must be assembled
        # from its actual start, not appended to an overlapping snapshot
        # fetched concurrently with those deltas.
        yield await self.entries(codex)
        # Codex's own thread status says whether its newest turn still runs.
        yield await stream.attached(resumed.thread.status)


class ConnectedItemStream(ItemStream):
    """Only the live subscription can advertise Stop for a source turn."""

    def __init__(self, server: CodexAppServer, codex: CodexConnection, **kwargs) -> None:
        super().__init__(server.thread, **kwargs)
        self.server = server
        self.codex = codex

    async def attached(self, status: ThreadStatus) -> RuntimeUpdate:
        return await status.attached(self.active_turn)

    async def active_turn(self) -> RuntimeUpdate:
        latest = LatestTurnPage.model_validate(await self.codex.call(LatestTurn(threadId=self.thread)))
        return latest.update(self)

    def turn_started(self, turn_id: NativeTurnId) -> TurnStarted:
        return InterruptibleTurnStarted(address=self.server.socket, turn_id=turn_id)


class CodexBridge(RetainedInstructions[ContextSegment], CodexAppServer,
                  DirectDeliveryBridge[CodexOptions]):
    state_directory = Path('.local/state/codex-comms-inbox')
    reconnect_seconds: ClassVar[float] = 1.0
    goal_harness = CodexGoalHarness

    def __init__(self, options: CodexOptions, address: SessionBinding, db: sqlite3.Connection) -> None:
        TranscriptBridge.__init__(self, options, address, db)
        CodexAppServer.__init__(self, address.thread, options.socket)

    @classmethod
    def add_arguments(cls, parser: argparse.ArgumentParser) -> None:
        parser.add_argument('--socket', default=str(CodexConnection.CONTROL_SOCKET))

    def session_process(self) -> ProcessIdentity:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.connect(self.socket)
            pid, _uid, _gid = struct.unpack(
                '3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
        return ProcessIdentity.capture(pid)

    async def session_worktree(self) -> Checkout:
        async with CodexConnection.open(self.socket) as codex:
            resumed = ResumedThread.model_validate(await codex.call(
                ResumeThread(threadId=self.thread)))
            return Checkout.from_wire(resumed.thread.cwd)

    async def transcript(self) -> AsyncIterator[RuntimeUpdate]:
        async with CodexConnection.open(self.socket) as codex:
            async with QuestionsOnBus(AskedQuestions(self.comms), partial(self.binding.recipient, self.comms),
                                      codex.respond, self.report_failure) as questions:
                stream = ConnectedItemStream(self, codex, questions=questions)
                async for update in self.opening(codex, stream):
                    yield update
                async for message in codex.incoming():
                    if (update := message.received(stream)) is not None:
                        yield update

    async def earlier(self, request: EarlierItems) -> None:
        transcript = await asyncio.to_thread(self.comms.transcripts.external, self.binding.bus)
        def pending():
            with transcript.reading() as records:
                return records.pending(request)
        if not await asyncio.to_thread(pending):
            return
        async with CodexConnection.open(self.socket) as codex:
            page = ItemsPage.model_validate(await codex.call(ItemsList(
                threadId=self.thread, cursor=request.request.cursor))).publication()
        await self.comms.bus.when_open(partial(EarlierPublishedPage(page.items, page.earlier, request).publish,
                                               ThreadOutput(transcript, self.comms.agents)))

    async def recorded_input(self, message: Message) -> str:
        """The input for ``message``, recorded on its attempt before it is sent: Codex echoes
        it, and the echo is judged against what was sent, never a rendering made later."""
        text = self.incoming_frame(message, await self.files_of(message)).text
        owner = self.comms.registry.require_lookup(
            self.binding.recipient(self.comms).require_recorded().lookup)
        watchers = tuple(watcher for watcher in WatcherRole.for_owner(
            owner, self.comms.relationships.shadows(watcher=owner.name)).segments()
            if watcher.needed_after(self.received_instructions.get(type(watcher), ())))
        text += "".join(watcher.text() for watcher in watchers)
        instructions = tuple(watcher.manifest(0) for watcher in watchers)
        sending = partial(replace, monitor=ContextInputMonitor(
            SentInputMonitor.digest((text,)), instructions))
        await self.coordinator_write(partial(self.attempt(message, UnconfirmedOutcome).apply, sending))
        return text

    async def deliver(self, message: Message) -> type[Outcome]:
        request = BusInput.for_message(self.thread, message.message_id,
                                       await self.recorded_input(message))
        retries = 0
        while True:
            try:
                async with CodexConnection.open(self.socket) as codex:
                    await codex.call(request)
            except (CodexDraining, aiohttp.ClientConnectorError) as absent:
                # Only these two prove no turn started: the connection never opened, or the server
                # refused while draining and asks for the same turn after reconnecting.
                if not retries:
                    self.log(f'Codex unavailable ({absent}); sending {message.message_id} once it is back')
                retries += 1
                await asyncio.sleep(self.reconnect_seconds)
                continue
            if retries:
                self.log(f'Codex is back; sent {message.message_id} after {retries} refused attempts')
            return AcceptedOutcome

    async def display_sent(self, result: SendResult, text: str) -> None:
        async with CodexConnection.open(self.socket) as codex:
            await codex.call(ResumeThread(threadId=self.thread))
            await codex.call(DisplayOutput(
                threadId=self.thread, clientUserMessageId=f'comms-out:{result.message.message_id}',
                toolOutput=ToolOutput(output=text)))


@dataclass(frozen=True)
class Connect(Watch[CodexBridge]):
    help = "Connect this Codex conversation and start its live inbox, replies and status"

    async def register(self, bridge: CodexBridge) -> None:
        await super().register(bridge)
        # A saved native transcript is not a live harness endpoint. Refuse before launch.
        await bridge.comms.bus.when_open(partial(
            bridge.comms.transcripts.external, bridge.address.bus))
        await bridge.session_worktree()

    async def execute(self, bridge: CodexBridge) -> None:
        command = (
            CodexInboxService.program,
            Watch.command_name(),
            '--state', str(bridge.options.base_state.absolute()),
            '--socket', str(Path(bridge.options.socket).absolute()),
            '--root', str(bridge.comms.root),
            '--bus-thread', bridge.binding.bus,
            '--session', bridge.binding.thread,
        )
        record = WatchRecord(bridge.binding.bus, str(bridge.comms.root), command,
                             bridge.options.base_state.absolute())
        await asyncio.to_thread(WatchClaim(bridge.binding.thread).enrol, record)
        service = CodexInboxService(bridge.binding.thread)
        await asyncio.to_thread(service.connect)
        print(f'Connected {bridge.binding.bus}; live inbox, replies and status started.',
              flush=True)


@dataclass(frozen=True)
class Resume(Operation[CodexBridge]):
    help = "Start the exact live Codex connection saved by connect"
    binding_session = SuppliedSession

    async def execute(self, bridge: CodexBridge) -> None:
        record = WatchClaim(bridge.binding.thread).recorded()
        if Path(record.command[0]).name != CodexInboxService.program:
            raise ValueError('This session is enrolled with a different harness')
        executable = LaunchRuntime.installed().interpreter.with_name(CodexInboxService.program)
        os.execv(executable, (str(executable), *record.command[1:]))


def main() -> None:
    run_bridge(CodexBridge, CodexOptions.parse(
        __doc__, CodexBridge.state_path(), CodexBridge))

