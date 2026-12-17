"""Goal controls use the caller's captured authority, independent of its transport."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from agent_comms.execution.goal_turn_permit import GoalTurnPermit
from agent_comms.nominal.field_codec import AttemptId, GoalId
from agent_comms.planning.goal_work import GoalObservation
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.presence_reads import ProcessOwner
from agent_comms.registry.thread_identity import ObservedTurn, ThreadIncarnation



class GoalFailureOwner(ProcessOwner, ABC):
    name: str
    goal: GoalObservation
    worktree: Checkout

    @abstractmethod
    def observed_turn(self, claim_scope: int) -> ObservedTurn: ...

    @property
    @abstractmethod
    def incarnation(self) -> ThreadIncarnation: ...

    @abstractmethod
    def require_goal_assignment(self, actor: ThreadIncarnation) -> None: ...


class FailureNotObserved(ValueError):
    """This lifecycle or record does not carry a bound passive failure."""

    def __init__(self, reason: str = "missing_binding") -> None:
        super().__init__(reason)


@dataclass(frozen=True, slots=True)
class GoalAttemptIdentity:
    goal_id: GoalId
    generation: int
    attempt_id: AttemptId


class GoalPermitSource(ABC):
    @abstractmethod
    def stopped_permit(self, goal_id: GoalId) -> GoalTurnPermit: ...


class GoalStoreSource[Store](ABC):
    @abstractmethod
    def open_goal_store(self) -> Store: ...


class GoalControlSource[Authority, Action, Subject, Declaration](ABC):
    @abstractmethod
    async def observed_goal(self, authority: Authority) -> Declaration: ...

    @abstractmethod
    async def change_goal_control(
        self, authority: Authority, action: type[Action], goal: Subject,
    ) -> Declaration: ...

    @abstractmethod
    async def set_goal_control(self, authority: Authority, text: str) -> Declaration: ...

    @abstractmethod
    async def retry_goal_control(self, authority: Authority, goal: Subject) -> Declaration: ...
