from abc import abstractmethod

from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.presence_reads import ProcessOwner
from agent_comms.registry.thread_identity import ObservedTurn
from abc import ABC
from agent_comms.planning.goal_work import GoalObservation
from agent_comms.registry.thread_identity import ThreadIncarnation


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
