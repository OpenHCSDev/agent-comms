"""Server-side execution of observation reads, discovered only when Core serves them."""

from __future__ import annotations

from agent_comms.coordination.work import CoordinationWork
from agent_comms.messaging.owner_scoped_read import OwnerScopedRead
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.request import ToolRequest
from agent_comms.transport.served_tools import ui_reads as _ui_reads
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms.transport.tool_request import ReadTool
from agent_comms.transport.tool_result import ToolResult
from agent_comms.ui_model.observation import ObservationServing


class CoreObservationServing(ObservationServing):
    """Core's serving implementation for shared Core reads and owner-scoped reads."""

    @classmethod
    def warm(cls) -> None:
        """Fast-path UI read handlers are already registered by importing `_ui_reads`."""
        _ = _ui_reads

    @classmethod
    def read_core(cls, operation: ToolRequest, comms: BusContext) -> object:
        # ReadTool is the served form of every ReadRequest, the very family LocalCoreAccess
        # routes here: Core reads and thread reads alike (comms_transcript_page is a thread
        # read). Serving only CoreRead made the child die on every thread read the UI sent.
        # A mutating request is not a ReadTool, so it never decodes or runs here.
        return ReadTool.serving(operation).apply_without_thread(comms, HumanCaller())

    @classmethod
    async def read_owner(
        cls, operation: ToolRequest, comms: BusContext, owner: ThreadIncarnation,
    ) -> ToolResult:
        cut = await CoordinationWork.run_worker(comms.registry.store.snapshot_with_authority)
        return await OwnerScopedRead.serving(operation).answer(comms, owner, cut)
