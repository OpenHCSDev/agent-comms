from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, ClassVar, Self

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.provider_records import ProviderDiagnosticError
from agent_comms.messaging.routing import (
    InstallResume,
    NoInstallResume,
    PendingInstallResume,
    Routing,
)
from agent_comms.nominal.field_codec import ToolCallId
from agent_comms.registry.activity import Activity, ActivityState, ObservedActivity

if TYPE_CHECKING:
    from agent_comms.execution.turn_lease import TurnLeaseFence
    from agent_comms.registry.agent_activity import AgentActivity


@dataclass(frozen=True)
class NativePhaseChanged(AgentEvent):
    """Actual native observer phase; never reconstructed from visible chunks."""
    phase: TurnPhase
    native_process: ProcessIdentity


class StallExempt:
    """Progress preserves this phase; an explicit transition replaces it."""

    def model_progress(self) -> TurnPhase:
        return self


class AcceptsPrompt:
    """A native observation proves that Pi accepted the current prompt."""


class NoFollowupTurnPhase:
    """A turn phase capability that refuses follow-up prompts."""

    def accepts_followup(self) -> bool:
        return False


class ClosingTurn(NoFollowupTurnPhase):
    """Native tail observations cannot reopen a closing turn."""

    def can_cancel(self) -> bool:
        return False

    def observed(self, phase: TurnPhase) -> Self:
        return self


class ActivityWord:
    """The activity alone names this phase: Ready while idle, Thinking on the model."""

    @property
    def activity_detail(self) -> str:
        return self.detail


@dataclass(frozen=True)
class TurnPhase(DeclaredFamily, affix="Phase"):
    """One phase owns watchdog behavior and its public control projection.

    A phase describes progress; it cannot permit native input or replay.
    The existing registry turn lease supplies identity independently of phase.
    """
    detail: str = ""

    stall_reason: ClassVar[str] = "model_no_progress"
    # An excursion (tool, retry, compaction) runs without RPC events; an input
    # queued behind it cannot start yet, so its start budget waits and the
    # excursion's own backstop bounds the stall instead.
    busy: ClassVar[bool] = True

    def input_start_wait(self, owner, active):
        """Select the input wait while awaiting start unless this phase pauses the input clock."""
        return owner.input_wait

    def accepts_followup(self) -> bool:
        return True

    def can_cancel(self) -> bool:
        return True

    def keeps_project_resume(self) -> bool:
        return True

    def install_resume_for(self, routing: Routing) -> InstallResume:
        return NoInstallResume()

    def keep_interrupted_resume(self, resume: InstallResume) -> InstallResume:
        return resume

    def interrupted_record_resume(self, record) -> InstallResume:
        return NoInstallResume()

    def holds_refusal_reports(self) -> bool:
        return False
    activity_state: ClassVar[ActivityState] = ActivityState.THINKING
    label: ClassVar[str] = "Waiting for model"

    @property
    def summary(self) -> str:
        return self.detail or self.label

    @property
    def activity_detail(self) -> str:
        return self.summary

    def activity_event(self, thread: str) -> Activity:
        """Record this phase's declared activity, without observation-only readiness."""
        return Activity.create(thread, self.activity_state, " ".join(self.activity_detail.split()))

    def project_activity(self, activity: ObservedActivity) -> ObservedActivity:
        """Display this phase while preserving the acquired drain readiness."""
        return activity.with_status(self.activity_state, self.activity_detail)

    def active_wait(self, owner):
        """Select the actual wait capability rather than flatten it to a nullable timeout."""
        return owner.model_wait

    def quiet_phase(self, *, background_tasks: tuple[str, ...]) -> TurnPhase:
        """Phase to enter when output goes silent after streaming a reply."""
        del background_tasks
        return self

    def input_started(self) -> TurnPhase:
        return ModelWaitPhase()

    def tool_started(self, tool_id: ToolCallId, title: str) -> TurnPhase:
        return ToolRunningPhase(tools=((tool_id, title),))

    def tool_ended(self, tool_id: ToolCallId) -> TurnPhase:
        return ModelWaitPhase()

    def compacting(self) -> TurnPhase:
        return CompactionPhase(resume=self)

    def compaction_ended(self) -> TurnPhase:
        return self

    def observed(self, phase: TurnPhase) -> TurnPhase:
        return phase

    def model_progress(self) -> TurnPhase:
        return ModelWaitPhase()

    def stalled(self) -> TurnPhase:
        return self

    def stall_message(self, budget: float) -> str:
        return f"Model produced no RPC progress for {budget:g} seconds."

    def phase_effects(self, agents: AgentActivity, lease: TurnLeaseFence) -> None:
        agents.publish_phase()


class Excursion(TurnPhase, declared_name=None):
    def input_start_wait(self, owner, active):
        return active


class StallExemptExcursion(StallExempt, Excursion, declared_name=None):
    """Excursion phase exempt from stall detection."""


class NoModelWait(StallExemptExcursion, declared_name=None):
    """Native-owned excursions have no Core model-progress deadline."""

    def active_wait(self, owner):
        return owner.unbounded_wait


class PromptAcceptancePhase(TurnPhase):
    activity_state = ActivityState.STARTING
    stall_reason = "prompt_acceptance_timeout"
    label = "Waiting for input start"

    def stall_message(self, budget: float) -> str:
        return f"Pi did not accept the prompt within {budget:g} seconds."


class PreparingPhase(TurnPhase):
    activity_state = ActivityState.STARTING
    label = "Preparing input"


class NonFollowupTurnPhase(NoFollowupTurnPhase, TurnPhase, declared_name=None):
    """A turn phase that does not accept follow-up prompts."""


class IdleTurnPhase(ActivityWord, NonFollowupTurnPhase, declared_name=None):
    """An idle non-followup phase that cannot be cancelled."""

    busy = False
    activity_state = ActivityState.IDLE

    def can_cancel(self) -> bool:
        return False


class IdlePhase(IdleTurnPhase):
    label = "Ready"

    def phase_effects(self, agents: AgentActivity, lease: TurnLeaseFence) -> None:
        agents.finish_turn(lease)


class TranscriptAbsentPhase(IdleTurnPhase):
    label = "Connected"


class ClosingTurnPhase(ClosingTurn, TurnPhase, declared_name=None):
    """Turn phase while a turn is closing."""


@dataclass(frozen=True, kw_only=True)
class FailedPhase(ClosingTurnPhase):
    """The provider failed this turn; its owner reports the error and ends the turn."""

    error: ProviderDiagnosticError
    label = "Provider failed"


class CancellingPhase(ClosingTurnPhase):
    def keeps_project_resume(self) -> bool:
        return False

    def keep_interrupted_resume(self, resume: InstallResume) -> InstallResume:
        return NoInstallResume()
    label = "Cancelling"


class ShutdownPhase(ClosingTurnPhase):
    """Native shutdown cannot allow follow-ups or resume model activity."""

    activity_state = ActivityState.WORKING
    label = "Stopping"

    def install_resume_for(self, routing: Routing) -> InstallResume:
        return PendingInstallResume(routing)

    def interrupted_record_resume(self, record) -> InstallResume:
        return record.read().interrupted_resume(self)


class PublishingPhase(ClosingTurnPhase):
    label = "Finishing turn"


class ModelProgressPhase(StallExempt, TurnPhase, declared_name=None):
    """A stall-exempt phase while the model is actively running."""


class ModelWaitPhase(ActivityWord, ModelProgressPhase):
    pass


class ThinkingPhase(ModelWaitPhase):
    """Model is actively emitting reasoning/thought tokens."""

    label = "Thinking"


class ReplyingPhase(ModelProgressPhase):
    """Model is actively streaming its reply text."""

    label = "Replying"

    def quiet_phase(self, *, background_tasks: tuple[str, ...]) -> TurnPhase:
        return BackgroundTaskWaitPhase(tasks=background_tasks)


@dataclass(frozen=True)
class BackgroundTaskWaitPhase(NoModelWait):
    """Reply text stopped streaming while a background task, timer, or subagent holds the ACP turn open.

    agy holds ``session/prompt`` open while the task runs and wakes the model when it
    ends; silence here is waiting, never a stall, and incoming messages steer concurrently."""

    tasks: tuple[str, ...] = ()
    activity_state = ActivityState.WORKING
    label = "Waiting on background task"

    @property
    def summary(self) -> str:
        if self.detail:
            return self.detail
        if self.tasks:
            return f"{self.label} ({len(self.tasks)})"
        return self.label


class SettlingStatsPhase(NonFollowupTurnPhase):
    label = "Finishing native statistics"


@dataclass(frozen=True)
class CompactionPhase(NoModelWait):
    """Pi streams the summary without RPC events; provider idle bounds its request."""

    resume: TurnPhase = field(default_factory=ModelWaitPhase)

    activity_state = ActivityState.WORKING
    label = "Compacting context"

    def compacting(self) -> TurnPhase:
        return self

    def input_started(self) -> TurnPhase:
        return replace(self, resume=self.resume.input_started())

    def tool_started(self, tool_id: ToolCallId, title: str) -> TurnPhase:
        return replace(self, resume=self.resume.tool_started(tool_id, title))

    def tool_ended(self, tool_id: ToolCallId) -> TurnPhase:
        return replace(self, resume=self.resume.tool_ended(tool_id))

    def compaction_ended(self) -> TurnPhase:
        return self.resume


class ProviderRetryPhase(StallExemptExcursion):
    stall_reason = "retry_no_progress"
    label = "Provider retry"
    # The recovery re-requests each refused empty response; its end event
    # reports the outcome, so a retried refusal never reports interim.
    def holds_refusal_reports(self) -> bool:
        return True


class SummarizationRetryPhase(StallExemptExcursion):
    stall_reason = "summarization_retry_no_progress"
    label = "Summary retry"


@dataclass(frozen=True)
class ToolRunningPhase(NoModelWait):
    """A running tool has no model budget; its terminal event ends the excursion."""

    tools: tuple[tuple[ToolCallId, str], ...] = ()
    activity_state = ActivityState.WORKING
    label = "Running tool"

    @property
    def summary(self) -> str:
        return self.detail or (self.tools[-1][1] if self.tools else self.label)

    def tool_started(self, tool_id: ToolCallId, title: str) -> TurnPhase:
        retained = tuple(item for item in self.tools if item[0] != tool_id)
        return replace(self, detail="", tools=(*retained, (tool_id, title)))

    def tool_ended(self, tool_id: ToolCallId) -> TurnPhase:
        retained = tuple(item for item in self.tools if item[0] != tool_id)
        return replace(self, tools=retained) if retained else ModelWaitPhase()
    def stalled(self) -> TurnPhase:
        return ModelWaitPhase()
