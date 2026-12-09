from __future__ import annotations

from abc import abstractmethod

from agent_comms.execution.acp_extension import TranscriptSnapshotUpdate
from agent_comms.messaging.read_basis import NoDisplaySelection, ReadAuthority
from agent_comms.transcript.transcript_wire import CapturedTranscriptRead
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.request import ServedToolDiscovery
from agent_comms.transport.tool_declaration import ToolDeclaration


class BusRead[Result](ServedToolDiscovery, ToolDeclaration):
    """One operation owns its arguments and its read; the boundary supplies authority."""

    @abstractmethod
    def apply(self, comms: BusContext, caller: ReadAuthority) -> Result: ...


class UiRead[Result](BusRead[Result]):
    def read(self, comms: BusContext) -> Result:
        return self.apply(comms, NoDisplaySelection())


class CapturesTranscriptPage(UiRead):
    """A read whose answer is one captured transcript page: the page is the serving work,
    and the snapshot the wire carries is derived from it."""

    @abstractmethod
    def capture_as(self, comms: BusContext, reader: ReadAuthority) -> CapturedTranscriptRead: ...

    def apply(self, comms: BusContext, caller: ReadAuthority) -> TranscriptSnapshotUpdate:
        return TranscriptSnapshotUpdate.from_read(self.capture_as(comms, caller))
