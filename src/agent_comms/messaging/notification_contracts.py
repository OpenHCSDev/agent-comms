"""Notification callbacks use the original evidence/revision providers."""
from __future__ import annotations
from abc import ABC, abstractmethod
from agent_comms.messaging.human_read_cut import HumanReadCut
from agent_comms.messaging.notification_assignment import AssignmentSource
from agent_comms.messaging.revision_views import RevisionView
from agent_comms.transport.bus_contracts import BusRoot


class NotificationSource(AssignmentSource, HumanReadCut):
    """Share assignment and human-display reads across the same short-lived pass."""


class NotificationEvidenceSource[Evidence](BusRoot):
    __slots__ = ()

    @abstractmethod
    def notification_evidence(self) -> Evidence: ...




class RevisionChanges(ABC):
    __slots__ = ()

    @abstractmethod
    def changed_since(self, view: RevisionView, earlier: RevisionChanges) -> bool: ...
