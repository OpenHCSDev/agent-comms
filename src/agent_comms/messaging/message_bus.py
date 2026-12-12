from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

from agent_comms.messaging.live_bus import LivePublishedBus
from agent_comms.messaging.historical_views import (
    HistoricalBusReader,
    HumanTaskDisplayScope,
    SenderFilteredHistory,
)
from agent_comms.messaging.message_page import PageBounds
from agent_comms.messaging.messages import Message
from agent_comms.messaging.publisher import Publisher
from agent_comms.messaging.read_basis import ChannelDisplayScope
from agent_comms.registry.registration import Registration
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.registry.threads import Thread


class MessageBus[Writes: Publisher](LivePublishedBus[Writes], HistoricalBusReader):
    def __init__(
        self, root: Path, registry: Registration, publisher: type[Writes],
    ):
        HistoricalBusReader.__init__(self, root, registry)
        self.publisher = publisher(self.bus, registry, self._channels, self.opened_activity)

    def recent_owner_messages(
        self,
        thread: Thread,
        snapshot: RegistrySnapshot,
        *,
        limit: int = 5,
    ) -> tuple[Message, ...]:
        """Return the owner's last ``limit`` human task messages targeting this thread
        or any of its subscribed channels, oldest first."""
        if limit <= 0:
            return ()
        targets = frozenset({
            *snapshot.names_for(thread.name),
            *(f"#{tag}" for tag in thread.tags),
        })
        scope = HumanTaskDisplayScope(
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
