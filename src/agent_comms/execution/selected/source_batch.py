from dataclasses import dataclass

from python_introspect.nominal.text_digest import TextDigest

from agent_comms.coordination.assignment_store import AssignmentStore
from agent_comms.coordination.errors import IdentityConflict
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.execution.native_failures import NativePiUnavailable
from agent_comms.execution.context_provenance import WireProvenance
from agent_comms.execution.turn_context import ReplyRouteSegment
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.messages import (
    InfoKind,
    Message,
)
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.nominal.field_codec import AssignmentId


@dataclass(frozen=True)
class SelectedSource:
    """An original delivery and its relation to the owning mutable claim store.

    Membership is captured once; lifecycle belongs to AssignmentStore. Native
    send stages separately capture exact rows for their reservation fences.
    """

    assignment_id: AssignmentId
    store: AssignmentStore
    delivery: Delivered

    @property
    def assignment(self) -> WakeAssignment:
        with self.store.session.read():
            current = self.store.get(self.assignment_id)
            current.require_committed_source(self.delivery)
            return current

    def require(self, owner) -> None:
        self.assignment.require_selected_source(self.delivery, owner)


@dataclass(frozen=True)
class SelectedSourceBatch:
    sources: tuple[SelectedSource, ...]

    def __post_init__(self):
        if not self.sources:
            raise IdentityConflict("Selected input needs original sources")
        if any(source.store is not self.sources[0].store for source in self.sources):
            raise IdentityConflict("Selected batch crosses assignment store ownership")
        assignments = self.assignments
        if len(set(self.assignment_ids)) != len(assignments):
            raise IdentityConflict("Selected batch repeats an original source")
        if tuple(sorted(assignments, key=lambda row: row.wire_seq)) != assignments:
            raise IdentityConflict("Selected batch changed original source order")
        if len({row.recipient_lookup for row in assignments}) != 1:
            raise IdentityConflict("Selected batch crosses recipient ownership")

    @classmethod
    def first_route(cls, sources: tuple[SelectedSource, ...]) -> SelectedSourceBatch:
        """One selected turn answers originals of one reply route and execution cohort.

        The answer is one shared text, so a batch mixing a direct and a channel
        request would post the direct answer into the channel. An assignment
        already bound to a deferred execution must retry only with that
        execution's own members, never coalesced with newer unengaged arrivals.
        The captured sources run in wire order, so the earliest route and cohort
        turns first and later ones stay pending for their own turns.
        """
        if not sources:
            return cls(sources)
        routes: dict[str | None, list[SelectedSource]] = {}
        for source in sources:
            routes.setdefault(source.delivery.message.exact_reply_target, []).append(source)
        if None in routes:
            # The original refusal covers the whole wave; no source is answered.
            return cls(sources)
        first = routes[next(iter(routes))]
        with first[0].store.session.read():
            cohorts: dict[str | None, list[SelectedSource]] = {}
            for source in first:
                cohorts.setdefault(source.assignment.lifecycle.execution_id, []).append(source)
        return cls(tuple(cohorts[next(iter(cohorts))]))

    @property
    def assignments(self) -> tuple[WakeAssignment, ...]:
        with self.sources[0].store.session.read():
            return tuple(source.assignment for source in self.sources)

    @property
    def assignment_ids(self) -> tuple[AssignmentId, ...]:
        return tuple(source.assignment_id for source in self.sources)

    @property
    def execution_id(self) -> str:
        return "wirev1" + TextDigest.hex_of(FieldCodec.compact(self.assignment_ids))

    @property
    def requires_triage(self) -> bool:
        # A mandatory FULL original already requires work. Its pending peers are
        # considered in that same original full input, not separate triage calls.
        return all(row.lifecycle.requires_selected_triage() for row in self.assignments)

    @property
    def target(self) -> str:
        """The batch's one original reply route, never a second route store."""
        return self.sources[0].delivery.message.exact_reply_target

    @property
    def provenance(self) -> tuple[WireProvenance, ...]:
        return tuple(WireProvenance(source.delivery.message.reference) for source in self.sources)

    def response_segment(self):
        """The reply route belongs to the original owners; no answer format is
        demanded of the model."""
        return ReplyRouteSegment.capture(self.provenance, targets=(self.target,))

    def response_message(self, text: str, sender: str) -> Message:
        """The model's one plain answer for this batch's one reply route.

        The turn already fixes the sender, target and type, so routing is not
        asked of the model and no answer shape is decoded. An empty answer is
        refused by Message's own empty-body rule (messages.py:144-145); this
        boundary only translates it to the recorded native-failure type. The
        Message value is a proposal only; the sending step owns the actual
        timestamp, audience and bus row.
        """
        try:
            return Message(sender, self.target, text.strip(), InfoKind)
        except ValueError as error:
            raise NativePiUnavailable("Native turn produced no publishable answer") from error
