"""Live published bus combining BusReader with live publication, without historical views."""

from __future__ import annotations

from pathlib import Path

from agent_comms.messaging.bus_reader import BusReader
from agent_comms.messaging.published_bus import PublishedBus
from agent_comms.messaging.publisher import Publisher
from agent_comms.registry.registration import Registration


class LivePublishedBus[Writes: Publisher](PublishedBus[Writes], BusReader):
    """Live publication and read resources without historical presentation machinery."""

    def __init__(
        self, root: Path, registry: Registration, publisher: type[Writes],
    ) -> None:
        BusReader.__init__(self, root, registry)
        self.publisher = publisher(self.bus, registry, self._channels, self.opened_activity)
