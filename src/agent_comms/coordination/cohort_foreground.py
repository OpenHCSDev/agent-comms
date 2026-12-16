"""Accept committed initial cohort rows addressed to one durable recipient."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.messaging.message_bus import MessageBus
from agent_comms.nominal.field_codec import RootId, ThreadLookup
from agent_comms.registry.registry_document import RegistrySnapshot


@dataclass(frozen=True, kw_only=True)
class DrainRecipient:
    """Who one drain is for: the bus it reads, its private root and its registered thread.

    Every step of a drain inherits these; none takes them as arguments. The thread's lookup
    is read from the registry cut each step already holds, never carried in beside it.
    """

    bus: MessageBus
    root_id: RootId
    thread_name: str

    def recorded_lookup(self, registry: RegistrySnapshot) -> ThreadLookup:
        return registry.require(self.thread_name).incarnation.require_recorded().lookup



