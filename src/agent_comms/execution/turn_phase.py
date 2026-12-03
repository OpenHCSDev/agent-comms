from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, ClassVar, Self

from agent_comms.execution.agent_event import AgentEvent
from agent_comms.execution.process_identity import ProcessIdentity
from agent_comms.execution.provider_records import ProviderDiagnosticError
from agent_comms.nominal.declared_family import DeclaredFamily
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


class SilenceEndings[Ending](ABC):
    """The endings a backend gives a stream silent past its phase's budget."""

    @classmethod
    @abstractmethod
    def stalled(cls, message: str) -> Ending: ...

    @classmethod
    @abstractmethod
    def held(cls) -> Ending: ...


class NoModelWait:
    """Native-owned excursions have no Core model-progress deadline."""

    def model_wait[Wait](self, backstop: Wait, unbounded: Wait) -> Wait:
        return unbounded

    def silence_budget(self, *, model_wait: float, post_reply_wait: float) -> float | None:
        del model_wait, post_reply_wait
        return None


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

    def records_install_resume(self) -> bool:
        return False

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

    def model_wait[Wait](self, backstop: Wait, unbounded: Wait) -> Wait:
        """Select the actual wait capability rather than flatten it to a nullable timeout."""
        return backstop

    def quiet_phase(self, *, background_tasks: tuple[str, ...]) -> TurnPhase:
        """Phase to enter when output goes silent with no open foreground tools."""
        del background_tasks
        return self

    def silence_budget(self, *, model_wait: float, post_reply_wait: float) -> float | None:
        """Maximum silent duration before an ACP stream is treated as stalled, or None if unbounded."""
        del post_reply_wait
        return model_wait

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

    def silence_ending[Ending](self, budget: float, endings: type[SilenceEndings[Ending]]) -> Ending:
        """How a stream silent past this phase's budget ends: a stall cancels the turn."""
        return endings.stalled(self.stalled().stall_message(budget))

    def phase_effects(self, agents: AgentActivity, lease: TurnLeaseFence) -> None:
        agents.publish_phase()


class Excursion(TurnPhase, declared_name=None):
    def input_start_wait(self, owner, active):
        return active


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


class IdlePhase(ActivityWord, NonFollowupTurnPhase):
    busy = False

    def can_cancel(self) -> bool:
        return False
    activity_state = ActivityState.IDLE
    label = "Ready"

    def phase_effects(self, agents: AgentActivity, lease: TurnLeaseFence) -> None:
        agents.finish_turn(lease)


class TranscriptAbsentPhase(ActivityWord, NonFollowupTurnPhase):
    busy = False

    def can_cancel(self) -> bool:
        return False
    activity_state = ActivityState.IDLE
    label = "Connected"


@dataclass(frozen=True, kw_only=True)
class FailedPhase(ClosingTurn, TurnPhase):
    """The provider failed this turn; its owner reports the error and ends the turn."""

    error: ProviderDiagnosticError
    label = "Provider failed"


class CancellingPhase(ClosingTurn, TurnPhase):
    def keeps_project_resume(self) -> bool:
        return False
    label = "Cancelling"


class ShutdownPhase(ClosingTurn, TurnPhase):
    """Native shutdown cannot allow follow-ups or resume model activity."""

    activity_state = ActivityState.WORKING
    label = "Stopping"

    def records_install_resume(self) -> bool:
        return True


class PublishingPhase(ClosingTurn, TurnPhase):
    label = "Finishing turn"


class ModelWaitPhase(StallExempt, ActivityWord, TurnPhase):
    pass


class ThinkingPhase(ModelWaitPhase):
    """Model is actively emitting reasoning/thought tokens."""

    label = "Thinking"


class ReplyingPhase(ModelWaitPhase):
    """Model is actively streaming its reply text."""

    label = "Replying"

    @property
    def activity_detail(self) -> str:
        return self.summary

    def quiet_phase(self, *, background_tasks: tuple[str, ...]) -> TurnPhase:
        return BackgroundTaskWaitPhase(tasks=background_tasks)


@dataclass(frozen=True)
class BackgroundTaskWaitPhase(StallExempt, Excursion):
    """Reply text stopped streaming, but a background task still holds the ACP turn open.

    agy holds ``session/prompt`` open while the task runs and wakes the model when it
    ends, so silence here is the model waiting, never a stall: past the budget the turn
    ends with its reply and the next turn continues the held prompt."""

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

    def silence_budget(self, *, model_wait: float, post_reply_wait: float) -> float | None:
        del model_wait
        return post_reply_wait

    def silence_ending[Ending](self, budget: float, endings: type[SilenceEndings[Ending]]) -> Ending:
        del budget
        return endings.held()


class SettlingStatsPhase(NonFollowupTurnPhase):
    label = "Finishing native statistics"


@dataclass(frozen=True)
class CompactionPhase(StallExempt, NoModelWait, Excursion):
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


class ProviderRetryPhase(StallExempt, Excursion):
    stall_reason = "retry_no_progress"
    label = "Provider retry"
    # The recovery re-requests each refused empty response; its end event
    # reports the outcome, so a retried refusal never reports interim.
    def holds_refusal_reports(self) -> bool:
        return True


class SummarizationRetryPhase(StallExempt, Excursion):
    stall_reason = "summarization_retry_no_progress"
    label = "Summary retry"


@dataclass(frozen=True)
class ToolRunningPhase(StallExempt, NoModelWait, Excursion):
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
