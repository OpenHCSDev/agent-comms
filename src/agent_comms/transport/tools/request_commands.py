"""Native access to the same request operations the team CLI serves."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from agent_comms.team.request import RequestVerb
from agent_comms.team.team_comms import TeamComms
from agent_comms.team.team_verb import OrderActionResult
from agent_comms.transport.request import tool_field
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_request import ThreadToolRequest, WorkArea
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class RequestReply(ToolResult):
    result: OrderActionResult

    def compact_text(self) -> str:
        return "\n".join(self.result.lines())


@dataclass(frozen=True, kw_only=True)
class CommsRequestTool(WorkArea, ThreadToolRequest[RequestReply, TeamComms]):
    label = "Shared requests"
    description = (
        "Read, record, join, leave or complete shared requests. Original asks and work "
        "history survive departures. Joining never takes another person's goal. "
        "The authenticated caller supplies the acting identity."
    )
    action: Annotated[RequestVerb, *tool_field("Request operation and its declared arguments")]

    def apply(self, comms: TeamComms, caller: ThreadCaller) -> RequestReply:
        return RequestReply(self.action.execute(comms, caller.identity(comms)))
