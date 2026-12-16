"""The watcher role follows explicit current assignments, never inherited chat."""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.nominal.text_digest import TextDigest

from agent_comms.execution.context_owner import ContextOwner
from agent_comms.execution.context_provenance import FileProvenance, OwnerProvenance
from agent_comms.execution.turn_context import ReceivedInstructions, SuppliedSegment
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.relationship_store import ShadowRelation
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.team.package import TeamPackage


class WatcherRole:
    """An assigned role supplies instructions; an unassigned role supplies none."""

    def segments(self) -> tuple[WatcherSegment, ...]:
        return ()

    def guidance(self) -> tuple[str, ...]:
        return tuple(segment.cue() for segment in self.segments())

    @classmethod
    def for_owner(cls, owner: ContextOwner, assignments: tuple[ShadowRelation, ...]) -> WatcherRole:
        assigned = tuple(sorted(
            {row.target_incarnation for row in assignments
             if row.watcher_incarnation == owner.incarnation},
            key=lambda identity: (identity.name, identity.created_at),
        ))
        if not assigned:
            return UnassignedWatcher()
        path = TeamPackage.watcher_skill()
        raw = path.read_bytes()
        revision = TextDigest.hex_of(FieldCodec.compact(FieldCodec.encode(assigned)))
        return WatcherSegment(
            provenance=(
                OwnerProvenance(owner=owner.incarnation, revision=revision),
                FileProvenance(path=str(path), sha256=TextDigest.hex_of(raw)),
            ),
            targets=assigned,
            content=raw.decode("utf-8"),
        )


class UnassignedWatcher(WatcherRole):
    """Inheriting a conversation does not assign its previous participant's role."""


@dataclass(frozen=True, kw_only=True)
class WatcherSegment(SuppliedSegment, ReceivedInstructions, WatcherRole):
    """A role delivered once per retained context and whenever its assignments change."""

    targets: tuple[ThreadIncarnation, ...]

    def segments(self) -> tuple[WatcherSegment, ...]:
        return (self,)

    def assignment_header(self) -> str:
        return ("\n\nExplicit watcher assignments: "
                + ", ".join(identity.name for identity in self.targets) + "\n\n")

    def text(self) -> str:
        return self.assignment_header() + self.content + "\n\n"

    def cue(self) -> str:
        """The packaged wake section on the existing rule-refresh delivery."""
        return self.assignment_header() + TeamPackage.watcher_cue()
