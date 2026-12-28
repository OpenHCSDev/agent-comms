"""Restart preflight refusals own whether an unsignalled request may wait."""

from abc import abstractmethod
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.errors import RelationViolationError


class RestartRefusal(RelationViolationError, DeclaredFamily, affix="Refusal"):
    message: ClassVar[str]

    def __init__(self):
        super().__init__(self.message)

    @abstractmethod
    def queue_state(self): ...


class WaitForIdle(RestartRefusal, declared_name=None):
    def queue_state(self):
        from agent_comms.execution.restart_queue import PendingRestart

        return PendingRestart()


class ChangedSelection(RestartRefusal, declared_name=None):
    def queue_state(self):
        from agent_comms.execution.restart_queue import StaleRestart

        return StaleRestart(reason=str(self))


class OwnerMaintenancePendingRefusal(WaitForIdle):
    message = "Maintenance is holding new owner restarts."


class OwnerBusyRefusal(WaitForIdle):
    message = "Wait until the owner is idle before restart."


class OwnerChangedBeforeFenceRefusal(WaitForIdle):
    message = "Idle owner changed before restart fence."


class OwnerGenerationChangedRefusal(ChangedSelection):
    message = "Owner claim_scope generation changed before restart."


class OwnerSelectionChangedRefusal(ChangedSelection):
    message = "Owner selection changed before restart."
