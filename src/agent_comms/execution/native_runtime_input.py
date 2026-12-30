"""Declared native input and cursor rows, never reconstructed native proof.

These original coordination.sqlite3 rows retain irreplaceable reservation,
permission to send and live-context ownership. Installation never resets them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import partial
from typing import Annotated

from metaclass_registry.class_fact import ClassFact
from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.coordination.errors import (
    IdentityConflict,
    StaleFence,
)
from agent_comms.coordination.tables.executions import ExecutionRecord
from agent_comms.coordination.tables.participants import OwnerGenerations, Participants
from agent_comms.coordination.tables.responses import ResponseObligation
from agent_comms.coordination.tables.notification_evidence import BumpsNotificationEvidenceRevision
from agent_comms.execution.native_input_proof import (
    NativeContextProof,
    NativeContextRecord,
    NativeInputLocation,
)
from agent_comms.execution.native_input_record import (
    NativeColumn,
    NativeInputContext,
    NativeInputExecution,
    NativeInputPosition,
    NativeInputRecord,
    NativeRuntimeTable,
    NativeStageStorage,
    RecordedNativePosition,
    TriageNativeExecution,
    UnrecordedNativeColumn,
    UnrecordedNativePosition,
)
from agent_comms.execution.native_session_reopen import (
    NativeSessionIdentity,
    NoPiSessionId,
    NoSessionRetention,
    PiSessionId,
)
from agent_comms.execution.transcript_record_base import PublishedReplyRevision
from agent_comms.execution.selected.triage import (
    AbsentTriageDecisionRecord,
    RecordedTriageText,
    TriageDecisionRecord,
)
from agent_comms.execution.turn_item import FreshNativeId
from python_introspect.nominal.field_codec import (
    FieldCodec,
    MalformedRecord,
    NativeContext,
    Sha256Text,
)
from agent_comms.nominal.field_codec import (
    InputId,
    RootId,
    SlotId,
    ThreadLookup,
    ToolCallId,
)
from agent_comms.storage.typed_table import (
    LOCAL_TABLE_SOURCE,
    AttachedPracticeRebuild,
    Column,
    FrozenColumn,
    IntegerStorage,
    MonotoneColumns,
    NonDecreasing,
    RequiredUpdateColumns,
    RetainsChildren,
    StableReferenceColumns,
    TableReference,
    TableSchema,
    TableSource,
    TextStorage,
    WithoutRowid,
    WriteOnceColumns,
    sql_literal,
)
from agent_comms.transport.tool_declaration import SelectedToolDenied
from abc import abstractmethod
from pathlib import Path
from agent_comms.errors import RelationViolationError
from agent_comms.execution.pi_vocabulary import PendingStopReason, PiStopReason
from python_introspect.nominal.field_codec import JsonShapeFamily, JsonShapeMember
from agent_comms.registry.thread_identity import ClaimedIdentity, GenerationCounter

class NativeClaimEpoch(DeclaredFamily, JsonShapeFamily, JsonShapeMember, affix="NativeClaim"):
    @abstractmethod
    def matches(self, claimed_generation: int) -> bool: ...

    @abstractmethod
    def sent_by_lineage(self, claimed_generation: int) -> bool:
        """This thread sent the input under this claim or an earlier, fenced one."""

    @abstractmethod
    def reservation_violation(self) -> bool: ...

    def record(self, row, db, claimed_generation: int, session: NativeSessionIdentity) -> None:
        raise StaleFence("native input claim_scope was already bound")

    @abstractmethod
    def require_release(self, acknowledgement, snapshot, current) -> None: ...

    def recovery_stop_reason(self) -> type[PiStopReason]:
        """Owner loss without a terminal proof leaves the input uncertain."""
        return PendingStopReason

    @abstractmethod
    def recovery_session_files(self, row, stopped_owner) -> tuple[Path, ...]:
        """Find session files for the input's selection or the stopped process's selection."""
@dataclass(frozen=True)
class UnrecordedNativeClaim(NativeClaimEpoch):
    # Represent SQL NULL explicitly, rather than using an optional send state.
    value: None = None

    def matches(self, claimed_generation: int) -> bool:
        return False

    def sent_by_lineage(self, claimed_generation: int) -> bool:
        return False

    def reservation_violation(self) -> bool:
        return False

    def record(self, row, db, claimed_generation: int, session: NativeSessionIdentity) -> None:
        updated = row.update(
            db,
            where="input_id=? AND {sent_owner_claimed_generation} IS NULL",
            parameters=(row.input_id,),
            sent_owner_claimed_generation=RecordedNativeClaim(claimed_generation),
            session_id=session.session_id,
            session_file=session.session_file,
        )
        if updated.rowcount != 1:
            raise StaleFence("native input claim_scope was already bound")

    def require_release(self, acknowledgement, snapshot, current) -> None:
        # No sending claim was recorded. OwnerRelease has already checked the
        # original process; no successor claim or turn can prove more about it.
        pass

    def recovery_session_files(self, row, stopped_owner) -> tuple[Path, ...]:
        # VerifiedOwnerLoss holds the registry boundary while observing resources.
        return tuple(files.session for files in stopped_owner.runtime.storage_files())
@dataclass(frozen=True)
class RecordedNativeClaim(NativeClaimEpoch):
    value: int

    def __post_init__(self) -> None:
        GenerationCounter.require_positive(self.value)

    def matches(self, claimed_generation: int) -> bool:
        return self.value == claimed_generation

    def sent_by_lineage(self, claimed_generation: int) -> bool:
        # Claims only grow per name; a later one is a newer writer, never ours.
        return self.value <= claimed_generation

    def reservation_violation(self) -> bool:
        return True

    def require_release(self, acknowledgement, snapshot, current) -> None:
        sent = ClaimedIdentity(current.incarnation, self.value)
        fence = ClaimedIdentity(acknowledgement.incarnation(), acknowledgement.before)
        if not fence.includes(sent):
            raise RelationViolationError("Native release predates the sending claim_scope")
        if snapshot.claim_generation(current.name) == acknowledgement.after:
            acknowledgement.require_retired_for(snapshot)
            snapshot.status(current.name).require_stopped()

    def recovery_session_files(self, row, stopped_owner) -> tuple[Path, ...]:
        # The original send contract authorized only journals inside this
        # recipient's native-sessions directory, and recorded selected identity
        # later, with the context acknowledgement. That directory remains checked by
        # VerifiedOwnerLoss. New send grants atomically record the selected file;
        # keep its additional subprocess check whenever it exists. Neither
        # representation permits borrowing the replacement owner's selection.
        return tuple(session.path for session in row.selected_session.present())


@dataclass(frozen=True)
class NativeRuntimeInput(
    BumpsNotificationEvidenceRevision,
    RetainsChildren,
    WriteOnceColumns,
    RequiredUpdateColumns,
    NativeInputRecord,
    NativeInputContext,
    WithoutRowid,
):
    @classmethod
    def context_entered_from(cls, members: str, assignment: str) -> str:
        """The member inputs of ``assignment`` whose session entry committed them to context.

        Membership alone is no evidence: an input can hold an assignment and never enter context.
        """
        return (f"FROM {cls.declared_name} n JOIN {members} AS member ON member.input_id=n.input_id "
                f"WHERE member.assignment_id={assignment} AND n.session_entry_id IS NOT NULL")

    @classmethod
    def notification_context_sql(cls) -> str:
        """Native context evidence for the caller's bounded assignment window ``w``."""
        triage_stage = sql_literal(TriageNativeExecution)
        return (
            "WITH member AS MATERIALIZED (SELECT m.input_id,m.assignment_id,m.ordinal,m.attempt "
            f"FROM ({cls.source_membership_sql()}) m "
            "WHERE m.assignment_id IN (SELECT assignment_id FROM w)) "
            "SELECT w.assignment_id,"
            f"EXISTS (SELECT 1 FROM {cls.declared_name} n "
            "JOIN member ON member.input_id=n.input_id "
            "WHERE member.assignment_id=w.assignment_id "
            f"AND n.stage={triage_stage} AND n.session_entry_id IS NULL) AS triage_inflight,"
            f"(SELECT n.committed_at_ms {cls.context_entered_from('member', 'w.assignment_id')} "
            f"ORDER BY CASE n.stage WHEN {triage_stage} THEN 0 ELSE 1 END,"
            # A re-asked claim has two triage inputs; it entered context at its first attempt.
            "member.ordinal,member.attempt,n.input_id LIMIT 1) AS context_committed_at_ms FROM w"
        )

    @ClassFact
    @staticmethod
    def write_once_columns(cls: type[NativeRuntimeInput]) -> tuple[str, ...]:
        # The declared context group is immutable, not the later triage verdict.
        return (
            "sent_owner_claimed_generation",
            "session_id",
            "session_file",
            "verdict",
            *(
                plan.name
                for plan in FieldCodec.field_plans(cls)
                if NativeContext.single(plan.annotation)
            ),
        )

    required_update_columns = ('sent_owner_claimed_generation',)

    @classmethod
    def source_membership_sql(
        cls, *, table_source: TableSource = LOCAL_TABLE_SOURCE,
    ) -> str:
        return " UNION ALL ".join(
            member.source_membership_sql(table_source=table_source)
            for member in NativeInputExecution.members_with(NativeInputExecution)
        )

    @classmethod
    def retain_sessions(
        cls, original: AttachedPracticeRebuild, identities: Iterable[NativeSessionIdentity],
    ) -> int:
        """Select the original SQL session group, never an input-id-only association.

        A selected journal and recorded session id must both agree. Raw retention
        preserves absent context/claim fields; selection grants no native proof.
        """
        return original.retain_keys(cls, tuple(
            {"session_id": identity.session_id, "session_file": identity.session_file}
            for identity in identities
        ))

    @classmethod
    def retain_required_rows(
        cls, original: AttachedPracticeRebuild, schema: type[TableSchema],
    ) -> int:
        """Keep original triage/cursor children and the stage-owned source claims.

        Triage membership has no declared assignment FK. Its existing stage
        query, not a parallel retention join or roster, owns that relationship.
        Membership comes from the original attachment; only selected native ids
        come from the destination.
        """
        changed = super().retain_required_rows(original, schema)
        for native in cls.stream(original.destination):
            for assignment in native.execution.source_assignments(
                original.destination, native.input_id, table_source=original.source,
            ):
                changed += assignment.retain_original(original)
        return changed

    def __post_init__(self):
        self.execution
        # The selected identity and the later context acknowledgement are separate
        # acquisition phases of this ORIGINAL row, never two source selectors.
        self.session_id.selected_session(self)
        self.reference

    @property
    def reference_session_id(self) -> PiSessionId:
        return self.session_id.require_recorded_session()

    @property
    def selected_session(self) -> NativeSessionIdentity | NoSessionRetention:
        """The original SQL session group owns its selected and absent cases."""
        return self.session_id.selected_session(self)

    @property
    def context_anchor(self) -> NativeColumn:
        return self.session_entry_id

    def require_session_identity(self) -> NativeSessionIdentity:
        """Recover the source originally attested before this row's raw writer."""
        try:
            return FieldCodec.decode(
                NativeSessionIdentity,
                {"sessionId": self.session_id, "sessionFile": self.session_file},
            )
        except MalformedRecord as error:
            raise IdentityConflict("Native input has no recorded selected session") from error

    def require_context_proof(self) -> NativeContextProof:
        """Recover the original committed acknowledgement, never manufacture it from a path."""
        self.reference.require_recorded()
        values = {item.name: self.context_value(item.name)
                  for item, _wire in FieldCodec.record_fields(NativeContextRecord)}
        return FieldCodec.construct(NativeContextRecord, values).at(
            self.require_session_identity().path,
            session_entry_start=self.session_entry_start.offset,
        )

    @property
    def execution(self) -> NativeInputExecution:
        try:
            return self.stage.from_columns(self.execution_id, self.attempt_ordinal)
        except MalformedRecord as error:
            raise IdentityConflict("Native input execution columns conflict with their stage") from error

    @classmethod
    def for_native_user(cls, db, reader, user, *, session_id):
        """The original authorized native file/input owns stage and publication.

        Viewer names and current registry owners cannot classify inherited or
        saved native history. A recorded acknowledgement additionally seals the exact
        original user entry; a precommit authorized row still owns its stage.
        """
        rows = [row for input_id in user.input_id.present() for row in cls.select(
            db, where="input_id=? AND session_file=? AND session_id=?",
            parameters=(input_id, str(reader.path), session_id),
        )]
        for row in rows:
            user.require_tracked_user()
            row.reference.require_transcript_identity(row.session_entry_id, user)
        return rows

    @classmethod
    def transcript_projection(cls, db, reader, record, owner_lookup, *, user, session_id):
        """Borrow original stage/replies; defer rendering until SQL closes.

        No current lifecycle witness is retained. These original identities are
        frozen; TranscriptRead's original publication revision fences appends.
        """
        entry = record.entry
        originals, publications = (), ()
        if user and user.message.input_id.is_reported() and db:
            originals = cls.for_native_user(db, reader, user, session_id=session_id)
            if entry.final_reply:
                for original in originals:
                    publications = original.published_replies(db, user, owner_lookup)
        for original in originals:
            return partial(original.execution.transcript_events, entry, user=user), publications
        # Untracked/detached history is not classified by text or native role.
        return entry.events, publications

    @classmethod
    def publication_revision(cls, root, reader, owner_lookup) -> PublishedReplyRevision:
        """Read only this native source's committed original reply relations.

        Published evidences and their input/attempt links are immutable. Their
        maximum sequence and cardinality change on publication or proof reset;
        unrelated owner activity cannot revoke a prepared page. No counter or
        projection is persisted, and the read closes before presentation work.
        """
        from agent_comms.transcript.transcripts import TranscriptRead

        with TranscriptRead.publication_source(root) as db:
            if db is None:
                return PublishedReplyRevision(0, 0)
            return PublishedReplyRevision.read(
                db.execute(
                    "SELECT COALESCE(MAX(o.receipt_seq),0) AS through_seq, COUNT(DISTINCT n.input_id) AS inputs "
                    f"FROM {cls.declared_name} n JOIN {ExecutionRecord.declared_name} e "
                    "ON e.execution_id=n.execution_id AND e.owner_lookup=n.owner_lookup "
                    "AND e.current_attempt_ordinal=n.attempt_ordinal "
                    f"JOIN {ResponseObligation.declared_name} o ON o.execution_id=n.execution_id "
                    "WHERE n.owner_lookup=? AND n.session_file=? "
                    "AND n.session_id=? AND n.session_entry_id IS NOT NULL "
                    "AND o.receipt_seq IS NOT NULL",
                    (owner_lookup, str(reader.path), reader.session_id),
                )
            )[0]

    def published_replies(self, db, user, owner_lookup):
        """Only this original acknowledgement can lend its execution publication."""
        if self.owner_lookup != owner_lookup or not self.session_entry_id.holds(user.id):
            return ()
        return self.execution.published_replies(db, owner_lookup)

    input_id: Annotated[
        InputId,
        FrozenColumn(primary_key=True),
    ]
    stage: Annotated[
        type[NativeInputExecution], FrozenColumn(check=NativeInputExecution.sql_constraint("stage"))
    ]
    execution_id: Annotated[
        NativeColumn,
        FrozenColumn(
            references=TableReference(ExecutionRecord, ("execution_id",)), storage=TextStorage, nullable=True
        ),
    ]
    attempt_ordinal: Annotated[NativeColumn, FrozenColumn(storage=IntegerStorage, nullable=True)]
    owner_lookup: Annotated[
        ThreadLookup,
        FrozenColumn(references=TableReference(Participants, ("participant_lookup",))),
    ]
    owner_generation: Annotated[int, FrozenColumn(check="owner_generation>0")]
    owner_token_digest: Annotated[str, FrozenColumn(check="length(owner_token_digest)=64")]
    expected_prompt_digest: Annotated[str, Sha256Text, FrozenColumn()]
    """The digest of the request Pi must receive for this input. It was a row in a file of
    its own, written after the reservation: a whole SQLite snapshot (1.8 MB for 7,584
    inputs) read three times and rewritten with five fsyncs for every prompt, refused past
    32 MB, and an input could be reserved without one."""
    sent_owner_claimed_generation: Annotated[
        NativeClaimEpoch,
        Column(
            record_key=True,
            check="{sent_owner_claimed_generation}>0",
            storage=IntegerStorage,
            nullable=True,
        ),
    ] = field(default_factory=UnrecordedNativeClaim)
    session_id: PiSessionId | NoPiSessionId = NoPiSessionId()
    session_file: str | None = None
    session_entry_id: Annotated[NativeColumn, NativeContext(FreshNativeId), Column(storage=TextStorage, nullable=True)] = UnrecordedNativeColumn()
    session_entry_start: Annotated[
        NativeInputPosition,
        NativeInputLocation.position_column,
        NativeContext(RecordedNativePosition),
    ] = field(default_factory=UnrecordedNativePosition)
    request_generation: Annotated[NativeColumn, NativeContext(int), Column(storage=IntegerStorage, nullable=True)] = UnrecordedNativeColumn()
    llm_context_digest: Annotated[NativeColumn, NativeContext(str), Column(storage=TextStorage, nullable=True)] = UnrecordedNativeColumn()
    committed_at_ms: Annotated[NativeColumn, NativeContext(int), Column(storage=IntegerStorage, nullable=True)] = UnrecordedNativeColumn()
    verdict: Annotated[
        TriageDecisionRecord,
        Column(check=RecordedTriageText.sql_constraint("verdict"), storage=TextStorage, nullable=True),
    ] = AbsentTriageDecisionRecord()

    unique = (("execution_id", "attempt_ordinal"),)
    checks = (
        "(stage='triage' AND execution_id IS NULL AND attempt_ordinal IS NULL) OR "
        "(stage='full' AND execution_id IS NOT NULL AND attempt_ordinal>0)",
        "(session_id IS NULL AND session_file IS NULL) OR "
        "(session_id IS NOT NULL AND length(session_id)>0 AND session_file IS NOT NULL "
        "AND length(session_file)>0 AND {sent_owner_claimed_generation} IS NOT NULL)",
        "(session_entry_id IS NULL AND session_entry_start IS NULL AND request_generation IS NULL "
        "AND llm_context_digest IS NULL "
        "AND committed_at_ms IS NULL) OR "
        "(session_entry_id IS NOT NULL AND length(session_entry_id)>0 "
        "AND session_entry_start IS NOT NULL AND request_generation>0 "
        "AND length(llm_context_digest)=64 AND committed_at_ms>0 AND session_id IS NOT NULL)",
        "stage='triage' OR verdict IS NULL",
    )

    def require_dispatch(self, token_digest: str) -> None:
        """Only the original dispatch may acknowledge context or settle its result."""
        if self.owner_token_digest != token_digest:
            raise StaleFence("native proof belongs to a different dispatch")

    def commit_context(self, db: sqlite3.Connection, context: NativeContextProof) -> None:
        """Retain the first corroborated context, independently of terminal settlement."""
        if context.input_id != self.input_id:
            raise StaleFence("native context belongs to another reserved input")
        self.require_session_identity().require_context(context)
        self.reference.acknowledge_context(self, db, context)

    def write_context(self, db: sqlite3.Connection, context: NativeContextProof) -> None:
        """The unrecorded reference alone takes this first-write path."""
        updated = self.update(
            db,
            where="input_id=? AND session_entry_id IS NULL",
            parameters=(self.input_id,),
            **self.context_columns(context),
        )
        if updated.rowcount != 1:
            raise StaleFence("native proof was previously committed")

    def settle_verdict(self, db: sqlite3.Connection, verdict: TriageDecisionRecord) -> None:
        """The decision follows context entry; neither transition overwrites the other."""
        current = type(self).require(db, input_id=self.input_id)
        current.reference.require_recorded()
        current.verdict.require_undecided()
        updated = self.update(
            db, where="input_id=? AND verdict IS NULL", parameters=(self.input_id,), verdict=verdict
        )
        if updated.rowcount != 1:
            raise StaleFence("native triage verdict was previously settled")


class SelectedSlotState(DeclaredFamily, affix="Slot"):
    """Consumption is irreversible; only a matching live terminal can acknowledge it."""

    @classmethod
    def acknowledge(cls) -> type[SelectedSlotState]:
        raise SelectedToolDenied("Selected tool terminal was already acknowledged; no retry")

    @classmethod
    def require_acknowledged(cls) -> None:
        raise SelectedToolDenied("Selected tool outcome UNKNOWN; no terminal acknowledgement")


class ConsumedSlot(SelectedSlotState):
    @classmethod
    def acknowledge(cls) -> type[SelectedSlotState]:
        return AcknowledgedSlot


class AcknowledgedSlot(SelectedSlotState):
    @classmethod
    def require_acknowledged(cls) -> None:
        pass


@dataclass(frozen=True)
class SelectedToolSlot(NativeRuntimeTable, WithoutRowid):
    """The consumed slot and its live terminal acknowledgement, in one transaction store."""

    slot_id: Annotated[SlotId, FrozenColumn(primary_key=True)]
    call_id: Annotated[ToolCallId, FrozenColumn()]
    state: type[SelectedSlotState] = ConsumedSlot

    @classmethod
    def consume(
        cls, db: sqlite3.Connection, slot_id: SlotId, call_id: ToolCallId,
    ) -> None:
        if cls(slot_id, call_id).insert_if_absent(db).rowcount != 1:
            raise SelectedToolDenied("Selected tool input already consumed; outcome may be UNKNOWN")

    def require_call(self, call_id: ToolCallId) -> None:
        if self.call_id != call_id:
            raise SelectedToolDenied("Selected tool has no matching terminal acknowledgement")

    def acknowledge(self, db: sqlite3.Connection, call_id: ToolCallId) -> None:
        self.require_call(call_id)
        state = self.state.acknowledge()
        where, parameters = self._condition(
            "1", (), {"slot_id": self.slot_id, "state": self.state},
        )
        if self.update(db, where=where, parameters=parameters, state=state).rowcount != 1:
            raise SelectedToolDenied("Selected tool terminal changed; outcome UNKNOWN; no retry")

    def verify(self, call_id: ToolCallId) -> None:
        self.require_call(call_id)
        self.state.require_acknowledged()


@dataclass(frozen=True)
class CurrentNativeCursor(
    MonotoneColumns,
    StableReferenceColumns,
    NativeInputContext,
    WithoutRowid,
):
    column_orders = (NonDecreasing(("covered_seq", "injected_seq", "owner_generation", "owner_claimed_generation")),)
    reference_column = 'injected_seq'
    stable_reference_columns = ('input_id',)

    @property
    def context_anchor(self) -> NativeColumn:
        return self.session_id

    wire_root_id: Annotated[
        RootId,
        FrozenColumn(primary_key=True),
    ]
    recipient_lookup: Annotated[
        ThreadLookup,
        FrozenColumn(
            primary_key=True, references=TableReference(Participants, ("participant_lookup",))
        ),
    ]
    # One cursor per thread; the generations fence its last writer, they do not key it.
    owner_generation: Annotated[int, Column(check="owner_generation>0")]
    owner_claimed_generation: Annotated[
        int,
        Column(record_key=True, check="{owner_claimed_generation}>0"),
    ]

    @property
    def owner_identity(self):
        return OwnerGenerations(owner_lookup=self.recipient_lookup,  generation=self.owner_generation)

    covered_seq: Annotated[int, Column(check="covered_seq>=0")]
    injected_seq: Annotated[
        int, Column(check="injected_seq>=0 AND injected_seq<=covered_seq")
    ]
    input_id: Annotated[
        NativeColumn,
        Column(references=TableReference(NativeRuntimeInput, ("input_id",)), storage=TextStorage, nullable=True),
        NativeContext(InputId),
    ]
    stage: Annotated[
        NativeColumn,
        Column(
            check=NativeInputExecution.sql_constraint("stage"), storage=NativeStageStorage, nullable=True
        ),
        NativeContext(type[NativeInputExecution]),
    ]
    session_id: Annotated[
        NativeColumn, NativeContext(PiSessionId), Column(storage=TextStorage, nullable=True)
    ]
    request_generation: Annotated[NativeColumn, NativeContext(int), Column(storage=IntegerStorage, nullable=True)]

    checks = (
        "(injected_seq=0 AND input_id IS NULL AND stage IS NULL "
        "AND session_id IS NULL AND request_generation IS NULL) OR "
        "(injected_seq>0 AND input_id IS NOT NULL "
        "AND stage IS NOT NULL "
        "AND session_id IS NOT NULL AND request_generation>0)",
    )
