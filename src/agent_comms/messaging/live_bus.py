"""Live published bus combining BusReader with live publication, without historical views."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from pathlib import Path

from agent_comms.coordination.work import CoordinationWork
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.bus_reader import BusReader
from agent_comms.messaging.publisher import Publisher
from agent_comms.messaging.watched import FileSource
from agent_comms.registry.registration import Registration
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier, MaintenanceHeldError
from agent_comms.transport.bus_contracts import BusMessages


class LivePublishedBus[Writes: Publisher](BusMessages, BusReader):
    """Live publication and read resources without historical presentation machinery."""

    publisher: Writes
    def __init__(
        self, root: Path, registry: Registration, publisher: type[Writes],
    ) -> None:
        BusReader.__init__(self, root, registry)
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
