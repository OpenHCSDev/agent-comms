from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import aclosing
from pathlib import Path

from agent_comms.bus_contracts import BusMessages
from agent_comms.coordination.work import CoordinationWork
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.historical_views import HistoricalBusReader, SenderFilteredHistory
from agent_comms.messaging.message_page import PageBounds
from agent_comms.messaging.messages import Message
from agent_comms.messaging.published_bus import PublishedBus
from agent_comms.messaging.publisher import Publisher
from agent_comms.messaging.read_basis import ChannelDisplayScope, SenderDisplayScope
from agent_comms.messaging.watched import FileSource
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.threads import Thread
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier, MaintenanceHeldError


class MessageBus[Writes: Publisher](BusMessages, PublishedBus[Writes], HistoricalBusReader):
    def __init__(
        self, root: Path, registry: Registration, publisher: type[Writes],
    ):
        HistoricalBusReader.__init__(self, root, registry)
        self.publisher = publisher(self.bus, registry, self._channels, self.opened_activity)

    async def when_open[Result](self, operation: Callable[[], Result | Awaitable[Result]]) -> Result:
        while True:
            try:
                result = await CoordinationWork.run_worker(operation)
                return await result if inspect.isawaitable(result) else result
            except MaintenanceHeldError:
                await self.resumed()

    async def resumed(self) -> None:
        maintenance = MaintenanceBarrier(self._registry.store.path)
        async with aclosing(Bus.watch_sources(FileSource(maintenance.state_path))) as changes:
            async for _ in changes:
                if not maintenance.read().turn_pending:
                    return

    def recent_owner_messages(
        self,
        thread: Thread,
        snapshot: RegistrySnapshot,
        *,
        limit: int = 5,
    ) -> tuple[Message, ...]:
        """Return the owner's last ``limit`` verbatim bus messages targeting this thread
        or any of its subscribed channels, oldest first."""
        if limit <= 0:
            return ()
        targets = frozenset({
            *snapshot.names_for(thread.name),
            *(f"#{tag}" for tag in thread.tags),
        })
        scope = SenderDisplayScope(
            ChannelDisplayScope(thread.name, targets),
            SenderFilteredHistory.human_senders(snapshot),
        )
        with self.snapshot() as (_, source):
            return PageBounds(limit=limit).conversation(scope).read_opened(source).messages

    @staticmethod
    def format_owner_messages(messages: Sequence[Message]) -> str:
        """Render verbatim owner bus messages for compaction and /prime re-deals."""
        if not messages:
            return ""
        entries = []
        for message in messages:
            when = time.strftime("%H:%M", time.localtime(message.timestamp))
            where = message.target if message.target.startswith("#") else f"DM -> {message.target}"
            entries.append(f"> [{message.seq}-{message.message_id} · {where} · {when}] {message.body}")
        return "\n\n".join((
            "WHAT TRISTAN ACTUALLY SAID LAST ON THE BUS, verbatim, oldest first"
            " (DMs and subscribed channels):",
            *entries,
        ))

    def owner_bus_words(
        self,
        thread: Thread,
        snapshot: RegistrySnapshot,
        *,
        limit: int = 5,
    ) -> str:
        return self.format_owner_messages(self.recent_owner_messages(thread, snapshot, limit=limit))
