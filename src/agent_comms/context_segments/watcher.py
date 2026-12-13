"""The watcher role follows explicit current assignments, never inherited chat."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from agent_comms.execution.context_owner import ContextOwner
from agent_comms.execution.context_provenance import FileProvenance, OwnerProvenance
from agent_comms.execution.turn_context import ReceivedInstructions, SuppliedSegment
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.relationship_store import ShadowRelation
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.team.package import TeamPackage


@dataclass(frozen=True, kw_only=True)
class WatcherSegment(SuppliedSegment, ReceivedInstructions):
    """A role delivered once per retained context and whenever its assignments change."""

    targets: tuple[ThreadIncarnation, ...]

    def assignment_header(self) -> str:
        return ("\n\nExplicit watcher assignments: "
                + ", ".join(identity.name for identity in self.targets) + "\n\n")

    def text(self) -> str:
        return self.assignment_header() + self.content + "\n\n"

    def cue(self) -> str:
        """The packaged wake section on the existing rule-refresh delivery."""
        return self.assignment_header() + TeamPackage.watcher_cue()

    @classmethod
    def capture(
        cls, owner: ContextOwner, assignments: tuple[ShadowRelation, ...],
    ) -> WatcherSegment | None:
        assigned = tuple(sorted(
            {row.target_incarnation for row in assignments
             if row.watcher_incarnation == owner.incarnation},
            key=lambda identity: (identity.name, identity.created_at),
        ))
        if not assigned:
            return None
        path = TeamPackage.watcher_skill()
        raw = path.read_bytes()
        revision = hashlib.sha256(FieldCodec.compact(FieldCodec.encode(assigned)).encode()).hexdigest()
        return cls(
            provenance=(
                OwnerProvenance(owner=owner.incarnation, revision=revision),
                FileProvenance(path=str(path), sha256=hashlib.sha256(raw).hexdigest()),
            ),
            targets=assigned,
            content=raw.decode("utf-8"),
        )
