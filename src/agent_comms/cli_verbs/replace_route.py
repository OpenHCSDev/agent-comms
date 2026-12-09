from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agent_comms.cli_verbs.reply_output import ReplyOutput
from agent_comms.cli_verbs.cli_verb import RootCliCommand
from agent_comms.cli_verbs.cli_commands import RouteReplacedResult
from agent_comms.installer.active_route import (
    ActiveRoute,
    CommsRoute,
    active_route_path,
)
from agent_comms.installer.route_publication import route_new_bus
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.storage.locked_store import BusStoreFile


@dataclass(frozen=True, kw_only=True)
class ReplaceRouteCliCommand(RootCliCommand[RouteReplacedResult],
                             declared_name=ActiveRoute.repair_command):
    help = ("Route to --root's bus unless the active route file selects a bus; a file that "
            "selects none (unreadable, an old version, or naming a root gone or replaced) "
            "is kept beside the new one")

    def answer(self, root: Path) -> RouteReplacedResult:
        route = ActiveRoute(root, RecordedBusIdentity.capture(BusStoreFile.path_in(root)))
        return RouteReplacedResult(str(root), route_new_bus(route, active_route_path()))
