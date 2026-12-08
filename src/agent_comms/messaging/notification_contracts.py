"""Notification callbacks use the original evidence/revision providers."""
from __future__ import annotations
from abc import ABC, abstractmethod
from agent_comms.messaging.revision_views import RevisionView
from agent_comms.transport.bus_contracts import BusRoot


class NotificationEvidenceSource[Evidence](BusRoot):
    __slots__ = ()

    @abstractmethod
    def notification_evidence(self) -> Evidence: ...


class RecipientActivityRead[Notice, Assignment, Progress](ABC):
    __slots__ = ()

    @abstractmethod
    def displayed_recipient(self, notification, source, reads, document, snapshot): ...

    @abstractmethod
    def selected_response(self, notification: Notice, updated_at_ms: int, progress: Assignment) -> Notice: ...

    @abstractmethod
    def taken_response(self, notification: Notice, progress: Progress) -> Notice: ...

    @abstractmethod
    def shows_notification(self, notification: Notice, *, displayed: bool) -> bool: ...


class RevisionChanges(ABC):
    __slots__ = ()

    @abstractmethod
    def changed_since(self, view: RevisionView, earlier: RevisionChanges) -> bool: ...
