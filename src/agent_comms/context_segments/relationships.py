"""A thread's relations to its peers, shown in its context beside its instructions."""

from dataclasses import dataclass

from agent_comms.execution.context_provenance import OwnerProvenance
from agent_comms.execution.turn_context import InstructionSegment
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.registry.peer_relation import RelationRecord


@dataclass(frozen=True, kw_only=True)
class RelationshipsSegment(InstructionSegment):
    records: tuple[RelationRecord, ...]

    @classmethod
    def capture(cls, owner, relations):
        """Every relation ``owner`` has, in the order its peers are listed."""
        records = tuple(record for relation in relations for record in relation.records)
        if not records:
            return None
        return super().capture((OwnerProvenance.for_encoded(owner.incarnation, FieldCodec.encode(records)),), records=records)

    def values(self):
        return {"records": FieldCodec.compact(FieldCodec.encode(self.records))}
