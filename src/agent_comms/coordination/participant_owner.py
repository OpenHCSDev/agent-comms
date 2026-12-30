"""Cohort participant ownership verification under coordinator locks."""

from __future__ import annotations

import os
from dataclasses import dataclass

from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.errors import StaleFence
from agent_comms.coordination.tables.participants import OwnerGenerations
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.nominal.field_codec import ThreadLookup
from agent_comms.registry.threads import Thread


@dataclass(frozen=True)
class ParticipantOwner:
    thread: Thread
    generation: int

    def coordinator_identity(self, lookup: ThreadLookup) -> OwnerGenerations:
        return OwnerGenerations(owner_lookup=lookup, generation=self.generation)

    def require(self, store: Coordination, lookup: ThreadLookup) -> None:
        participant = store.participants.get(lookup)
        if not participant.committed or participant.owner_identity != self.coordinator_identity(
            lookup
        ):
            raise StaleFence("cohort participant generation changed")
        if self.thread.incarnation.require_recorded().lookup != lookup:
            raise StaleFence("cohort participant incarnation changed")
        if self.thread.process_identity != ProcessIdentity.capture(os.getpid()):
            raise StaleFence("cohort recipient is not this live registered owner generation")
        self.thread.role.require_executable(StaleFence("cohort participant is not executable"))
