"""Recovery incidents recorded against an attempt; settlement handles terminal incidents."""

from dataclasses import dataclass

from agent_comms.coordination.vocabulary import CoordinatorVocabulary
from agent_comms.nominal.lifecycle_capability import LifecycleCapability, Unresolved


@dataclass(frozen=True)
class RecoveryCondition(LifecycleCapability, CoordinatorVocabulary, affix="Recovery"):
    sql_names_key = "recovery_names"


class IncidentRecovery(Unresolved):
    pass


class IncidentRecoveryCondition(IncidentRecovery, RecoveryCondition, declared_name=None):
    """Recovery condition triggered by an incident."""


class ModelStalledRecovery(IncidentRecoveryCondition):
    pass


class AbortingRecovery(IncidentRecoveryCondition):
    pass


class RetryingRecovery(IncidentRecoveryCondition):
    pass


class ProviderUnavailableRecovery(IncidentRecoveryCondition):
    pass


class DeferredRecovery(RecoveryCondition):
    pass


class FailedRecovery(DeferredRecovery):
    pass


class RecoveredRecovery(RecoveryCondition):
    pass
