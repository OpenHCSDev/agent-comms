"""Base classes for owner-scoped reads served by a live native owner."""

from __future__ import annotations

from abc import abstractmethod

from agent_comms.comms import Comms
from agent_comms.errors import RelationViolationError
from agent_comms.messaging.owner_scoped_read import OwnerScopedRead
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.transport.runtime_server import AttachedRuntimeRequestContext
from agent_comms.transport.tool_result import ToolResult


class OwnedRead[Result: ToolResult = ToolResult](OwnerScopedRead[Result]):
    @abstractmethod
    async def owned(self, ctx: AttachedRuntimeRequestContext) -> Result: ...


class OwnerLiveRead[Result: ToolResult = ToolResult](OwnedRead[Result]):
    """This subfamily has no answer without the selected live native owner."""

    def unavailable(self, comms: Comms, owner: ThreadIncarnation) -> Result:
        raise RelationViolationError("The read requires the live native owner.")
