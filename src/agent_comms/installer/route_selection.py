"""A client's selection of the current Comms route.

The route owner (:mod:`agent_comms.installer.active_route`) validates the published
selection and private marker without constructing a service. Writes need no
route lock: each store refuses a write under maintenance inside its own write
transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agent_comms import errors
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.installer.active_route import CommsRoute, resolve_comms_route
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.storage.locked_store import BusStoreFile


@dataclass(frozen=True)
class SourceRequirement:
    """Contract for a context or route selection that validates its source."""

    def require_source(self, source):
        raise NotImplementedError


class RouteSelection(SourceRequirement):
    route: CommsRoute
    root: Path
    bus_identity: RecordedBusIdentity

    @classmethod
    def of(cls, root: LaunchRoot) -> RouteSelection:
        """Resolve the root held by this client, independent of the process default."""
        route = resolve_comms_route(root.path)
        selected_root = route.observe_root()
        return cls(
            route, selected_root, RecordedBusIdentity.capture(BusStoreFile.path_in(selected_root))
        )

    def root_is_current(self, source: str | Path) -> bool:
        """Whether a source belongs to this selection, not the process default."""
        return Path(source).expanduser().resolve() == self.root

    def require_source(self, source: str | Path) -> RouteSelection:
        """Refuse a foreign source before using this client's selection."""
        if not self.root_is_current(source):
            raise errors.RouteChangedError(errors.RouteChangedError.reader_sentence)
        return self
