"""Immutable original-source membership of one reserved triage input.

Full inputs derive membership from existing execution claims. This relation is
only for triage, before an execution exists: one row per member, keyed and
ordered like ``ExecutionAssignmentLink``. It contains no handling state.
"""

from dataclasses import dataclass
from typing import Annotated

from agent_comms.execution.native_input_record import NativeRuntimeTable
from agent_comms.execution.native_runtime_input import NativeRuntimeInput
from agent_comms.coordination.tables.notification_evidence import BumpsNotificationEvidenceRevision
from agent_comms.nominal.field_codec import AssignmentId, InputId
from agent_comms.storage.typed_table import (
    Column,
    GuardedInserts,
    ImmutableRows,
    TableReference,
    WithoutRowid,
)


@dataclass(frozen=True)
class TriageNativeSource(
    BumpsNotificationEvidenceRevision,
    GuardedInserts,
    ImmutableRows,
    NativeRuntimeTable,
    WithoutRowid,
    declared_name="native_runtime_triage_members",
):
    insert_condition = """(NOT EXISTS (SELECT 1 FROM native_runtime_input n
        WHERE n.input_id=NEW.input_id AND n.stage='triage'))
        OR NEW.ordinal != (SELECT count(*) FROM native_runtime_triage_members
        WHERE input_id=NEW.input_id)
        OR NOT EXISTS (SELECT 1 FROM wake_claims c JOIN native_runtime_input n
        ON n.input_id=NEW.input_id
        WHERE c.assignment_id=NEW.assignment_id AND c.recipient_lookup=n.owner_lookup)"""

    input_id: Annotated[
        InputId,
        Column(primary_key=True, references=TableReference(NativeRuntimeInput, ("input_id",)))
    ]
    ordinal: Annotated[int, Column(primary_key=True, check="ordinal>=0")]
    # An original source joins at most one triage input per attempt: attempt 0 is the
    # original ask, attempt 1 the single replacement an unparseable decision earns. The
    # (assignment_id, attempt) uniqueness also indexes the notification reads.
    assignment_id: Annotated[AssignmentId, Column()]
    attempt: Annotated[int, Column(check="attempt>=0")]

    unique = (("assignment_id", "attempt"),)
