"""Attempt store: owned coordinator state and transitions."""

from __future__ import annotations

from dataclasses import dataclass, replace

from agent_comms.coordination.assignment_states import EngagedAssignment
from agent_comms.coordination.attempt_start import AttemptStart
from agent_comms.coordination.attempt_states import (
    AttemptState,
    TerminalAttempt,
    UnknownOutcomeAttempt,
)
from agent_comms.coordination.errors import (
    IdentityConflict,
    CoordinationError,
    StaleFence,
    StaleRevision,
)
from agent_comms.coordination.owner_fence import OwnerFence
from agent_comms.coordination.reason_codes import GivenReasonCode, NoReasonCode, ReasonCode
from agent_comms.coordination.recovery_reader import RecoveryReader
from agent_comms.coordination.results import AlreadyApplied, Applied
from agent_comms.coordination.session import CoordinationCapture
from agent_comms.coordination.snapshot import RecoverySnapshot
from agent_comms.coordination.tables.assignments import WakeAssignment
from agent_comms.coordination.tables.attempts import AttemptRecord
from agent_comms.coordination.tables.executions import ReplayAssessments
from agent_comms.execution.turn_failure import TurnFailure


@dataclass(frozen=True, slots=True)
class StartResult:
    snapshot: RecoverySnapshot
    fence: OwnerFence




