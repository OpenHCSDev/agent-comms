"""Owner-fenced response publication across the coordinator and bus.

Tx1 freezes an intent without a bus append. For the bounded append/Tx2, acquire
the registry read lock, then the coordinator's exclusive write lock. The registry lock is retained through the fsynced append and SQL terminal
commit; an explicitly witnessed live owner can be checked on that revision.
A stop before the boundary refuses publication, whereas a concurrent stop
linearizes after commit. The
rollback-journal transaction only spans one bounded, fsynced local bus row;
ordinary bus reads are completed *before* acquiring a coordinator transaction.
A crash may still leave a frozen PUBLISHING intent plus a durable bus row. The
read-only resolver can settle an EXISTING exact acknowledgement using the retained
current owner fence, but never creates an absent row or manufactures owner loss.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Type

from agent_comms.coordination.attempt_states import SucceededAttempt
from agent_comms.coordination.cohort_schema import ClaimBatchAcknowledgements, CohortTable
from agent_comms.coordination.coordinator import Coordination
from agent_comms.coordination.errors import (
    CoordinationError,
    IdentityConflict,
    ResponseNotDispatched,
    StaleFence,
)
from agent_comms.coordination.obligation_states import PublishedResponse, PublishingResponse
from agent_comms.coordination.owner_fence import OwnerFence
from agent_comms.coordination.response_acknowledgement import canonical_publication_key
from agent_comms.coordination.reason_codes import NoReasonCode
from agent_comms.coordination.results import AlreadyApplied, Applied
from agent_comms.coordination.snapshot import RecoverySnapshot
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.coordination.tables.publications import (
    PublicationEvidence,
    PublicationIntents,
)
from agent_comms.coordination.tables.response_schema import PublicationAppendDispatches
from agent_comms.coordination.tables.responses import ResponseObligation
from agent_comms.execution.input_disposition import InputDispositions
from agent_comms.execution.native_input_owner import RegistryOwner
from agent_comms.execution.registry_identity_rules import RunningTurnRegistryCheck
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.messaging.message_bus import MessageBus
from agent_comms.messaging.messages import (
    ConversationRole,
    InfoKind,
    Message,
    MessageKind,
    MessageRole,
)
from agent_comms.messaging.publisher import ResponseWrites
from agent_comms.nominal.field_codec import MessageId, ThreadLookup
from agent_comms.registry.registry_privacy import RegistryPrivacy
from agent_comms.registry.registry_document import RegistrySnapshot
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.storage.typed_table import SqlValue, TypedRow
from dataclasses import replace
from python_introspect.nominal.text_digest import TextDigest
from agent_comms.coordination.response_acknowledgement import (
    KeyedResponseAcknowledgement,
    public_envelope_digest,
)
from agent_comms.messaging.audience_manifest import freeze_audience
from agent_comms.messaging.bus import KeyedPrivateRecord
from agent_comms.messaging.bus_publication import Delivered
from agent_comms.messaging.frozen_recipient import FrozenRecipient
from agent_comms.messaging.message_reference import MessageReference
from agent_comms.messaging.wake import OrdinaryControl
from abc import abstractmethod
from metaclass_registry.declared_family import DeclaredFamily
from agent_comms.messaging.audience_manifest import AudiencedMessage
from agent_comms.messaging.wake import MessageControl, resolve_wake_cohort
from agent_comms.waking.wake_policy import MessageAudience, RecipientDecision, WakeDecision

def unattempted_response_dispatches(
    store: Coordination, bus: MessageBus, snapshot: RecoverySnapshot,
) -> bool:
    """Prove every frozen reply stayed before the first append barrier.

    The acquired owner-loss capability calls this inside its settlement
    transaction. A dispatch, even without a bus row, remains uncertain.
    """
    _require_bound_stores(bus, store)
    if not store.session._connection.in_transaction:
        raise CoordinationError("unattempted response proof requires the settlement transaction")
    return all(
        PublicationAppendDispatches.one(
            store.session._connection, execution_id=intent.execution_id,
            exact_target=intent.exact_target,
        ) is None
        and intent.published_message(bus.bus) is None
        for intent in snapshot.publication_intents
    )


def resolve_retained_response_dispatches(
    store: Coordination, bus: MessageBus, boundary, *,
    owner_lookup: ThreadLookup, execution_id: str | None = None,
) -> tuple[RecoverySnapshot, ...]:
    """Finish only frozen responses whose exact keyed bus rows already exist.

    A live owner and a verified released owner share this one response-row
    resolver; neither path appends a second message or clears a pointer.
    """
    _require_bound_stores(bus, store)
    completed: list[RecoverySnapshot] = []
    wire_root_id = boundary.privacy.namespace
    with store.session.read():
        execution_ids = tuple(SqlValue.for_annotation(str).read(
            store.session._connection.execute(
                "SELECT DISTINCT i.execution_id FROM publication_intents i "
                "JOIN executions e ON e.execution_id=i.execution_id "
                "JOIN obligations o ON o.execution_id=i.execution_id "
                "AND o.exact_target=i.exact_target "
                "WHERE e.owner_lookup=? AND o.state=? AND NOT EXISTS "
                "(SELECT 1 FROM publication_receipts r "
                "WHERE r.execution_id=i.execution_id "
                "AND r.exact_target=i.exact_target) ORDER BY i.execution_id",
                (owner_lookup, PublishingResponse.declared_name),
            )
        ))
    for current_id in execution_ids:
        if execution_id is not None and current_id != execution_id:
            continue
        snapshot = store.get(current_id)
        if snapshot.execution.owner_lookup != owner_lookup:
            raise StaleFence("retained response belongs to another owner")
        for frozen in snapshot.publication_intents:
            if ResponseObligation.response_record(
                snapshot.publication_evidence, frozen.exact_target
            ) is not None:
                continue
            with boundary.registry_cut.current(), store.session.writing() as db:
                snapshot = store.get(current_id)
                _require_cohort_assignments(store, bus, snapshot, boundary.privacy)
                intent, obligation = snapshot.require_publishing_intent(
                    frozen.exact_target, boundary.registry
                )
                attempt = snapshot.require_current_attempt()
                dispatch = PublicationAppendDispatches.one(
                    db, execution_id=current_id, exact_target=frozen.exact_target
                )
                if dispatch is None:
                    raise ResponseNotDispatched("frozen response has no durable append dispatch")
                if not dispatch.matches_attempt(
                    wire_root_id, current_id, attempt.owner_generation,
                    attempt.attempt_ordinal, frozen.exact_target,
                ):
                    raise CoordinationError("no matching durable append dispatch")
                matched = intent.published_message(bus.bus)
                if matched is None:
                    raise CoordinationError("no keyed bus acknowledgement; no resend authorized")
                completed.append(
                    complete_response_dispatch(
                        dispatch, store, boundary, snapshot, intent, obligation, matched
                    )
                )
    return tuple(completed)


def complete_response_dispatch(
    dispatch: PublicationAppendDispatches,
    store: Coordination, boundary, snapshot: RecoverySnapshot,
    intent: PublicationIntents, obligation: ResponseObligation, matched: Message,
) -> RecoverySnapshot:
    """Record one exact durable keyed row and finish its original attempt."""
    attempt = snapshot.require_current_attempt()
    if not dispatch.matches_attempt(
        dispatch.wire_root_id, snapshot.execution.execution_id,
        attempt.owner_generation, attempt.attempt_ordinal, intent.exact_target,
    ):
        raise IdentityConflict("response dispatch belongs to another root or owner")
    now = store.session.now(max(snapshot.execution.updated_at_ms, attempt.updated_at_ms))
    PublicationEvidence(
        execution_id=intent.execution_id,
        exact_target=intent.exact_target,
        seq=matched.seq,
        message_id=matched.message_id,
        received_at_ms=now,
    ).insert(store.session._connection)
    ResponseObligation.update(
        store.session._connection,
        where="execution_id=? AND exact_target=? AND revision=?",
        parameters=(intent.execution_id, intent.exact_target, obligation.revision),
        lifecycle=PublishedResponse(matched.message_id, matched.seq),
        revision=obligation.revision + 1,
        updated_at_ms=store.session.now(obligation.updated_at_ms),
    )
    store.get(intent.execution_id).finish_publications(store.session, boundary)
    return store.get(intent.execution_id)


@dataclass(frozen=True)
class SelectedResponseRoute(TypedRow):
    message_id: MessageId
    exact_target: str
    envelope_digest: str
    audience_digest: str
    decisions_digest: str
    resolver_version: str
    policy_version: str
    recipient_lookup: ThreadLookup
    canonical_thread: str

    def require_source(self, initial, assignment: WakeAssignment) -> None:
        expected = SelectedResponseRoute(
            initial.message.message_id,
            initial.message.target,
            initial.wire_envelope_digest,
            initial.digest,
            ClaimBatchAcknowledgements.decision_hash(initial),
            assignment.resolver_version,
            assignment.policy_version,
            assignment.recipient_lookup,
            assignment.recipient,
        )
        if self != expected:
            raise IdentityConflict("response sealed route differs from committed source")


@dataclass(frozen=True, kw_only=True)
class LiveResponseOwner(RegistryOwner):
    """One captured registry owner; response finality does not depend on its goal."""

    check_type = RunningTurnRegistryCheck

    @property
    def recipient_lookup(self) -> ThreadLookup:
        return self.thread.incarnation.lookup

    def require_live(self, snapshot: RegistrySnapshot, fence: OwnerFence) -> None:
        # The registry resolves a renamed owner; its lookup keeps the fence valid.
        actual = self._snapshot_owner(
            snapshot, "response owner turn stopped or changed before publication", self.check_type,
        )
        if actual.incarnation.lookup != fence.owner_lookup:
            raise StaleFence("response turn belongs to a different fenced owner")
        self.require_active_turn()

    async def publish_responses(
        self, store_path: Path, bus: MessageBus[ResponseWrites], fence: OwnerFence,
        replies: tuple[Message, ...],
    ) -> RecoverySnapshot:
        """Wait for every route write before releasing the turn's resources.

        The worker owns its connection and each original ordered write fence.
        Only frozen proposals and the original owner/fence cross into it; no
        selected participant, caller connection or native work is transferred.
        """
        return await Coordination.run_async(
            store_path, partial(self._publish_owned, bus, fence, replies)
        )

    async def finish_without_response(
        self, store_path: Path, bus: MessageBus, fence: OwnerFence,
    ) -> RecoverySnapshot:
        return await Coordination.run_async(
            store_path, partial(self._finish_without_response, bus, fence),
        )

    def _finish_without_response(
        self, bus: MessageBus, fence: OwnerFence, store: Coordination,
    ) -> RecoverySnapshot:
        """Finish broadcast work under its original owner and source fences."""
        _require_bound_stores(bus, store)
        with store.session.capture(bus) as boundary:
            self.require_live(boundary.registry, fence)
            with boundary.registry_cut.current(), store.session.writing():
                snapshot, _ = store.require_fence(fence)
                for obligation in snapshot.require_wire_responses():
                    target = CommandTarget.named(obligation.exact_target).require_channel()
                    bus.require_channel(target.name).require_explicit_selected_reply()
                    _require_final_owner(
                        store, bus, fence, boundary.privacy, self, obligation.exact_target,
                    )
                snapshot.settle(store.session, SucceededAttempt(), NoReasonCode(), boundary, allow_unanswered_broadcast=True)
                return store.get(fence.execution_id)

    def resolve_retained(
        self, store: Coordination, bus: MessageBus
    ) -> tuple[RecoverySnapshot, ...]:
        """Complete only exact retained replies before this owner starts new work."""
        with store.session.capture(bus) as boundary:
            self.require_snapshot(
                boundary.registry, "response owner changed before retained resolution"
            )
            return resolve_retained_response_dispatches(
                store, bus, boundary, owner_lookup=self.recipient_lookup,
            )

    def _publish_owned(
        self, bus: MessageBus[ResponseWrites], fence: OwnerFence,
        replies: tuple[Message, ...], store: Coordination,
    ) -> RecoverySnapshot:
        # SelectedSourceBatch.response_message already requires a nonempty
        # original route. Preparation freezes all of them before the first
        # append, preserving the original multi-route algorithm.
        for reply in replies:
            prepare_fenced_response(
                store, bus, fence, reply.body,
                exact_target=reply.target, owner_witness=self,
            )
        published: RecoverySnapshot
        for reply in replies:
            published = publish_fenced_response(
                store, bus, fence, exact_target=reply.target, owner_witness=self,
            ).value
            published.require_published_evidence(reply.target)
        # The last canonical snapshot contains every original assignment.
        # Complete required dependency settlement before the acquired worker
        # can close or report cancellation; no input/goal is reconstructed.
        from agent_comms.comms import wire

        goals = wire(bus.bus.path.parent).goals
        for assignment in published.assignments:
            goals.consume_reply_wait(self, assignment.source)
        return published


def _require_bound_stores(bus: MessageBus, store: Coordination) -> None:
    if (
        store.session.path.name != store.session.filename
        or Path(bus.bus.path.parent).absolute() != Path(store.session.path.parent).absolute()
        or bus._registry.store.path.absolute() != (RegistryFile.path_in(bus.bus.path.parent)).absolute()
    ):
        raise IdentityConflict("response bus and coordinator have different trusted roots")


def _require_cohort_assignments(
    store: Coordination,
    bus: MessageBus,
    snapshot: RecoverySnapshot,
    privacy: RegistryPrivacy,
    *,
    terminal: bool = False,
) -> None:
    """Bind selected SQL facts to the ORIGINAL bus origin and exact reply route.

    A DM reply targets the original sender, not the DM's incoming target.
    Caller holds the original registry authority before the SQL transaction.
    """
    db = store.session._connection
    PublicationAppendDispatches.require_installed(db)
    CohortTable.require_installed(db)
    snapshot.require_wire_responses()
    wire_root_id = privacy.namespace
    with bus.bus.reading() as source:
        sequences = tuple(frozenset(assignment.wire_seq for assignment in snapshot.assignments))
        originals = dict(zip(sequences, source.deliveries_at(sequences)))
    for assignment in snapshot.assignments:
        initial = originals.get(assignment.wire_seq)
        routes_read = SelectedResponseRoute.read(
            db.execute(
                "SELECT r.message_id,r.exact_target,r.envelope_digest,r.audience_digest,"
                "r.decisions_digest,r.resolver_version,r.policy_version,m.recipient_lookup,"
                "d.canonical_thread FROM claim_batch_members m JOIN claim_batch_receipts r "
                "ON r.wire_root_id=m.wire_root_id AND r.wire_seq=m.wire_seq "
                "JOIN cohort_delivery_receipts d "
                "ON d.wire_root_id=m.wire_root_id AND d.wire_seq=m.wire_seq "
                "AND d.claim_id=m.claim_id "
                "WHERE m.claim_id=? AND m.wire_root_id=? AND r.sealed=1",
                (assignment.assignment_id, wire_root_id),
            )
        )
        if initial is None or len(routes_read) != 1:
            raise IdentityConflict("response claim lacks original bus/cohort authority")
        selected = {
            recipient.recipient_lookup
            for recipient, decision in zip(
                initial.recipients, initial.decisions, strict=True
            )
            for selected in decision.claim_decisions()
        }
        if assignment.source != initial.message.reference:
            raise IdentityConflict("response claim conflicts with original bus source")
        routes_read[0].require_source(initial, assignment)
        if assignment.recipient_lookup not in selected:
            raise IdentityConflict("response recipient was not selected by the original source")
        engagement = (
            assignment.lifecycle.require_completion()
            if terminal
            else assignment.lifecycle.require_engagement()
        )
        if engagement.exact_target != initial.message.exact_reply_target:
            raise IdentityConflict("response claim conflicts with original selected bus route")


def _require_final_owner(
    store: Coordination,
    bus: MessageBus,
    fence: OwnerFence,
    privacy: RegistryPrivacy,
    owner_witness: LiveResponseOwner,
    exact_target: str,
) -> RecoverySnapshot:
    snapshot, attempt = store.require_fence(fence)
    snapshot.require_final_response(owner_witness.recipient_lookup, exact_target)
    _require_cohort_assignments(store, bus, snapshot, privacy)
    return snapshot


def _answered_by(
    bus,
    boundary,
    owner: LiveResponseOwner,
    snapshot: RecoverySnapshot,
    obligation: ResponseObligation,
):
    """Selected originals and started inputs share the held native boundary."""
    lease = owner.thread.require_turn_lease()
    inputs = InputDispositions(bus.bus.path.parent).in_turn(lease.turn_id)
    with bus.bus.reading() as source:
        following = inputs.answered_by(
            lease, source, boundary.registry, obligation.exact_target,
            privacy=boundary.privacy,
        )
    return ResponseConversation.answer_references(snapshot, obligation, following)


def prepare_fenced_response(
    store: Coordination,
    bus: MessageBus[ResponseWrites],
    fence: OwnerFence,
    payload: str,
    *,
    exact_target: str,
    message_type: Type[MessageKind] = InfoKind,
    role: MessageRole = ConversationRole(),
    timestamp: float | None = None,
    owner_witness: LiveResponseOwner,
) -> Applied[PublicationIntents] | AlreadyApplied[PublicationIntents]:
    """Tx1: freeze the only legal reply envelope and publishing obligation.

    This is an explicitly test-gated coordinator API, not Pi context proof or an
    authorization to infer backend completion from text. Only the current owner
    fence plus final backend/death evidence can prepare it.
    """
    _require_bound_stores(bus, store)
    if not payload:
        raise ValueError("response payload must be nonempty")
    with store.session.capture(bus) as boundary:
        registry_snapshot = boundary.registry
        owner_witness.require_live(registry_snapshot, fence)
        # The boundary's registry revision is current for this whole write.
        with boundary.registry_cut.current(), store.session.writing() as db:
            snapshot = _require_final_owner(store, bus, fence, boundary.privacy, owner_witness, exact_target)
            execution = snapshot.execution
            obligation = snapshot.require_wire_response(exact_target)
            target = obligation.exact_target
            existing = ResponseObligation.response_record(snapshot.publication_intents, target)
            answers = _answered_by(
                bus, boundary, owner_witness, snapshot, obligation
            )
            if existing is not None:
                snapshot.require_existing_preparation(
                    Message(
                        registry_snapshot.born(execution.owner_lookup).name,
                        target,
                        payload,
                        message_type,
                        timestamp=existing.message.timestamp if timestamp is None else timestamp,
                        role=role,
                        answers=answers,
                    )
                )
                return AlreadyApplied(existing)
            obligation = snapshot.require_preparation(target)
            candidate = Message(
                registry_snapshot.born(execution.owner_lookup).name,
                target,
                payload,
                message_type,
                timestamp=time.time() if timestamp is None else timestamp,
                role=role,
                answers=answers,
            )
            intent = PublicationIntents(
                execution_id=execution.execution_id,
                exact_target=target,
                message=candidate,
                publication_key=canonical_publication_key(
                    execution.execution_id, target
                ),
                expected_message_id=candidate.message_id,
            )
            intent.insert(db)
            ResponseObligation.update(
                db,
                where="execution_id=? AND exact_target=? AND state='pending' AND revision=?",
                parameters=(execution.execution_id, target, obligation.revision),
                lifecycle=PublishingResponse(),
                revision=obligation.revision + 1,
                updated_at_ms=store.session.now(obligation.updated_at_ms),
            )
            return Applied(intent)


def _terminal_replay(
    store: Coordination,
    fence: OwnerFence,
    bus: MessageBus,
    privacy: RegistryPrivacy,
    owner_witness: LiveResponseOwner,
    exact_target: str,
) -> AlreadyApplied[RecoverySnapshot] | None:
    """A finished immutable acknowledgement may be re-read, never re-published."""
    snapshot = store.get(fence.execution_id)
    if ResponseObligation.response_record(snapshot.publication_evidence, exact_target) is None:
        return None
    if snapshot.execution.owner_lookup != owner_witness.recipient_lookup:
        raise StaleFence("finished response belongs to a different SQL recipient")
    attempt = snapshot.require_attempt()
    if attempt.authority != fence.authority:
        raise StaleFence("finished response is not this owner's original attempt")
    intent, acknowledgement = snapshot.require_published_evidence(exact_target)
    _require_cohort_assignments(store, bus, snapshot, privacy, terminal=snapshot.completed_response())
    matched = intent.published_message(bus.bus)
    if matched is None or matched.reference != acknowledgement.reference:
        raise CoordinationError("published SQL acknowledgement has no exact durable bus row")
    return AlreadyApplied(snapshot)


def _settle_fenced_response(
    store: Coordination,
    bus: MessageBus[ResponseWrites],
    fence: OwnerFence,
    *,
    allow_append: bool,
    exact_target: str,
    owner_witness: LiveResponseOwner,
) -> Applied[RecoverySnapshot] | AlreadyApplied[RecoverySnapshot]:
    _require_bound_stores(bus, store)
    # Dispatch, append and Tx2 each write under the boundary's one registry
    # revision; a registry write between them refuses the next. SQL's current
    # owner generation remains guarded by the transaction fence.
    with store.session.capture(bus) as boundary:
        registry_snapshot = boundary.registry
        owner_witness.require_live(registry_snapshot, fence)
        wire_root_id = boundary.privacy.namespace
        first_dispatch = False
        if allow_append:
            # A durable dispatch barrier BEFORE the external append distinguishes
            # a first attempt from a lost response/crash. If it commits but the
            # process dies before appending, no automatic retry is authorized.
            with boundary.registry_cut.current(), store.session.writing() as db:
                PublicationAppendDispatches.require_installed(db)
                terminal = _terminal_replay(store, fence, bus, boundary.privacy, owner_witness, exact_target)
                if terminal is not None:
                    return terminal
                snapshot = _require_final_owner(store, bus, fence, boundary.privacy, owner_witness, exact_target)
                snapshot.require_publishing_intent(exact_target, registry_snapshot)
                prior = PublicationAppendDispatches.one(db, execution_id=fence.execution_id, exact_target=exact_target)
                if prior is None:
                    PublicationAppendDispatches(
                        fence.execution_id,
                        exact_target,
                        wire_root_id,
                        fence.owner_generation,
                        fence.attempt_ordinal,
                        store.session.now(snapshot.execution.updated_at_ms),
                    ).insert(db)
                    first_dispatch = True
                elif not prior.matches(wire_root_id, fence, exact_target):
                    raise IdentityConflict("response dispatch belongs to another root or owner")
        with boundary.registry_cut.current(), store.session.writing() as db:
            PublicationAppendDispatches.require_installed(db)
            terminal = _terminal_replay(store, fence, bus, boundary.privacy, owner_witness, exact_target)
            if terminal is not None:
                return terminal
            snapshot = _require_final_owner(store, bus, fence, boundary.privacy, owner_witness, exact_target)
            intent, obligation = snapshot.require_publishing_intent(exact_target, registry_snapshot)
            dispatch = PublicationAppendDispatches.one(db, execution_id=fence.execution_id, exact_target=exact_target)
            if dispatch is None or not dispatch.matches(wire_root_id, fence, exact_target):
                raise CoordinationError("no matching durable append dispatch")
            matched = intent.published_message(bus.bus)
            if matched is None:
                if not first_dispatch:
                    raise CoordinationError("no keyed bus acknowledgement; no resend authorized")
                # This call created the durable dispatch barrier, and owns the
                # only authorized first append while its final fence is locked.

                conversation = ResponseConversation.capture(bus, snapshot, obligation, boundary.privacy, registry_snapshot)
                matched = bus.publisher._publish_keyed_response_unlocked(
                    intent, conversation=conversation, registry_snapshot=registry_snapshot, activity=boundary.activity
                )
            return Applied(
                complete_response_dispatch(dispatch, store, boundary, snapshot, intent, obligation, matched)
            )


def publish_fenced_response(
    store: Coordination,
    bus: MessageBus[ResponseWrites],
    fence: OwnerFence,
    *,
    exact_target: str,
    owner_witness: LiveResponseOwner,
) -> Applied[RecoverySnapshot] | AlreadyApplied[RecoverySnapshot]:
    """Explicit one-time owner append + Tx2. Never call after an uncertain crash."""
    return _settle_fenced_response(
        store, bus, fence, allow_append=True, exact_target=exact_target, owner_witness=owner_witness
    )



class DeliveryPolicy(DeclaredFamily, affix="DeliveryPolicy"):
    @staticmethod
    @abstractmethod
    def resolve(
        message: AudiencedMessage, control: type[MessageControl]
    ) -> tuple[RecipientDecision, ...]: ...
class InitialDeliveryPolicy(DeliveryPolicy):
    @staticmethod
    def resolve(
        message: AudiencedMessage, control: type[MessageControl]
    ) -> tuple[RecipientDecision, ...]:
        return resolve_wake_cohort(message, control=control)
class ResponseDeliveryPolicy(DeliveryPolicy):
    @staticmethod
    def resolve(
        message: AudiencedMessage, control: type[MessageControl]
    ) -> tuple[RecipientDecision, ...]:
        mode = message.role.response_wake_mode()
        return tuple(
            WakeDecision(member.recipient_lookup, MessageAudience.COLLECTIVE, mode)
            for member in message.recipients
        )
@dataclass(frozen=True)
class ResponseConversation:
    responder: FrozenRecipient
    obligation: ResponseObligation
    sources: tuple[Delivered, ...]
    privacy: RegistryPrivacy

    @classmethod
    def source_references(cls, snapshot, obligation: ResponseObligation) -> tuple[MessageReference, ...]:
        """The selected original messages belonging to this exact reply route."""
        if obligation.execution_id != snapshot.execution.execution_id:
            raise IdentityConflict("Response obligation belongs to another execution")
        originals = tuple(
            assignment.source for assignment in snapshot.assignments
            if assignment.lifecycle.exact_target == obligation.exact_target
        )
        if not originals:
            raise IdentityConflict("Response obligation has no original conversation")
        return originals

    @classmethod
    def answer_references(
        cls, snapshot, obligation: ResponseObligation, following: tuple[MessageReference, ...]
    ) -> tuple[MessageReference, ...]:
        return tuple(dict.fromkeys((*cls.source_references(snapshot, obligation), *following)))

    @classmethod
    def capture(cls, bus, snapshot, obligation: ResponseObligation, privacy: RegistryPrivacy, registry):
        originals = cls.source_references(snapshot, obligation)
        sources = bus.bus.deliveries_for_references(originals)
        if len(sources) != len(originals):
            raise IdentityConflict("Response obligation has no complete original conversation")
        if {source.message.reference for source in sources} != set(originals):
            raise IdentityConflict("Response conversation lost an original source")
        if any(source.message.exact_reply_target != obligation.exact_target for source in sources):
            raise IdentityConflict("Response obligation differs from its original routes")
        return cls(
            FrozenRecipient(snapshot.execution.owner_lookup, registry.born(snapshot.execution.owner_lookup).name),
            obligation,
            sources,
            privacy,
        )

    def audience(self, message: Message):
        if message.sender != self.responder.canonical_thread:
            raise IdentityConflict("Response conversation sender changed")
        if message.target != self.obligation.exact_target:
            raise IdentityConflict("Response conversation route changed")
        members = {}
        for source in self.sources:
            if source.message.exact_reply_target != self.obligation.exact_target:
                raise IdentityConflict("Response conversation differs from original route")
            participants = list(source.recipients)
            participants.extend(source.message.sender_role.executor(
                FrozenRecipient(source.sender_lookup, source.sender)
            ))
            if not any(member.recipient_lookup == self.responder.recipient_lookup
                       for member in source.recipients):
                raise IdentityConflict("Responder was not in original frozen audience")
            for member in participants:
                # Names belong to these original envelopes. A participant can
                # have been renamed between sources without changing identity.
                members.setdefault(member.recipient_lookup, member)
        members.pop(self.responder.recipient_lookup, None)
        recipients = CommandTarget.named(self.obligation.exact_target).response_recipients(tuple(members.values()))
        revision = TextDigest.hex_of("\n".join(source.digest for source in self.sources))
        return freeze_audience(
            message,
            recipients,
            revision,
            sender_lookup=self.responder.recipient_lookup,
            sender_name=self.responder.canonical_thread,
        )

    def record(self, seq: int, message: Message, intent) -> KeyedPrivateRecord:
        stored = replace(message, seq=seq)
        audience = self.audience(stored)
        decisions = ResponseDeliveryPolicy.resolve(
            audience, OrdinaryControl,
        )
        return KeyedPrivateRecord.from_message(
            audience, decisions=decisions,
            control=OrdinaryControl.declared_name,
            acknowledgement=KeyedResponseAcknowledgement(
                self.privacy.namespace, intent.execution_id, intent.publication_key,
                public_envelope_digest(stored.to_wire()),
            ),
        )
