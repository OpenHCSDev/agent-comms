"""Message-surface interests and publications, discovered by the observation codec."""

from __future__ import annotations

from dataclasses import dataclass

from python_introspect.nominal.field_codec import TaggedRecordMember

from agent_comms.storage.file_append import AppendedBytes
from agent_comms.team.team_hud import TeamBoardCut
from agent_comms.team.team_hud_records import TeammateDetail
from agent_comms.transport.background_runs import BackgroundRun, BackgroundRunStore
from agent_comms.ui_model.observation import (
    InterestRequest,
    ObservationRequest,
    Observed,
    ReadAnswered,
)


@dataclass(frozen=True)
class TeammateAnswered(ReadAnswered):
    value: TeammateDetail


@dataclass(frozen=True)
class TeamHudObserved(Observed):
    """The selected atomic board cut and its publication-owned changes."""

    cut: TeamBoardCut


@dataclass(frozen=True)
class RunOutputInterest:
    """One reader's request identity and borrowed execution record; never a new run owner."""

    request_id: int
    run: BackgroundRun

    def current(self, store: BackgroundRunStore) -> BackgroundRun:
        """Resolve through the store; a supplied log path grants no filesystem access."""
        current = store.run(self.run.run_id).require_present()
        if not current.same_execution(self.run):
            raise ValueError(f"The requested execution changed: {self.run.run_id}")
        return current


@dataclass(frozen=True)
class ObserveRunOutputs(InterestRequest):
    interests: frozenset[RunOutputInterest]


@dataclass(frozen=True)
class StopRunOutputs(TaggedRecordMember, ObservationRequest):
    """Retire output readers without changing execution or its store."""


@dataclass(frozen=True)
class RunOutputObserved(Observed):
    interest: RunOutputInterest
    run: BackgroundRun
    chunk: AppendedBytes

    @property
    def final(self) -> bool:
        """Only an ended execution at its captured EOF has no further input."""
        return not self.run.state.still_running() and self.chunk.stop == self.chunk.revision.size


@dataclass(frozen=True)
class RunOutputUnreadable(Observed):
    """A lost cut or retired execution is visible to its reader, not hidden or restarted."""

    interest: RunOutputInterest
    error: Exception
