"""Live team-command bus composition shared by standalone team tools and full Core."""

from __future__ import annotations

from abc import abstractmethod
from functools import cached_property
from pathlib import Path

from agent_comms.installer.active_route import CommsRoute, resolve_comms_route
from agent_comms.messaging.live_bus import LivePublishedBus
from agent_comms.messaging.publisher import OwnerPublisher
from agent_comms.messaging.sending import Messaging
from agent_comms.planning.goal_management import Goals
from agent_comms.planning.progress_claims import ProblemClaimContext
from agent_comms.registry.route_client import ActivityClient
from agent_comms.registry.thread_archiver import RegisteredThreadArchiver
from agent_comms.transport.bus_contracts import BusThreads, TeamBusContext


class TeamComms(ActivityClient, TeamBusContext, ProblemClaimContext):
    """The team-command capability: registry, activity, goals, messaging, archiving, and bus."""

    @cached_property
    def goals(self) -> Goals:
        return Goals(self.root, self.registry, self.bus, self.agents)

    @cached_property
    def messaging(self) -> Messaging:
        return Messaging(self.root, self.registry, self.bus, self.goals)

    @cached_property
    def threads(self) -> BusThreads:
        return RegisteredThreadArchiver(self.registry, self.agents)

    @property
    @abstractmethod
    def bus(self) -> LivePublishedBus[OwnerPublisher]: ...


class TeamClient(TeamComms):
    """A standalone team command, without transcript, UI, ACP, or Core runtime state."""

    @cached_property
    def bus(self) -> LivePublishedBus[OwnerPublisher]:
        return LivePublishedBus(self.root, self.registry, OwnerPublisher)


def team_wire(root: Path | str | None = None) -> TeamClient:
    """Build the team-command composition from an explicit or published root."""
    return TeamClient(resolve_comms_route(root))
