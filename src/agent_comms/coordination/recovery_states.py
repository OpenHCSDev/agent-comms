"""Recovery incidents recorded against an attempt; settlement handles terminal incidents."""

from dataclasses import dataclass

from agent_comms.coordination.vocabulary import CoordinatorVocabulary
from agent_comms.nominal.lifecycle_capability import LifecycleCapability, Unresolved


@dataclass(frozen=True)
class RecoveryCondition(LifecycleCapability, CoordinatorVocabulary, affix="Recovery"):
    sql_names_key = "recovery_names"


class IncidentRecovery(Unresolved):
    pass


class ModelStalledRecovery(IncidentRecovery, RecoveryCondition):
    pass


class AbortingRecovery(IncidentRecovery, RecoveryCondition):
    pass


class RetryingRecovery(IncidentRecovery, RecoveryCondition):
    pass


class ProviderUnavailableRecovery(IncidentRecovery, RecoveryCondition):
    pass


class DeferredRecovery(RecoveryCondition):
    pass


class FailedRecovery(DeferredRecovery):
    pass


class RecoveredRecovery(RecoveryCondition):
    pass
