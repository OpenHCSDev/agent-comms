"""A UI grant asking, while it still answers, for its own grant again."""

from dataclasses import dataclass

from agent_comms.transport.connector_profile import UiCredential
from agent_comms.transport.request import ToolRequest
from agent_comms.transport.tool_result import ToolResult


@dataclass(frozen=True)
class UiGrantRenewed(ToolResult):
    """The fresh credential. Its holder keeps the endpoint and the route it reached the
    connector by, which are its own facts, and swaps this in."""

    credential: UiCredential


class RenewUiGrantTool:
    """What renewing says it does, for the client's request and the connector's tool alike."""

    label = "Renew UI grant"
    description = (
        "Trade the UI grant this call arrived under for a fresh one with the same access and "
        "bus, lasting as long as a profile the tailnet hands out. The old grant ends the first "
        "time the new one is used."
    )


@dataclass(frozen=True, kw_only=True)
class CommsRenewUiGrantTool(RenewUiGrantTool, ToolRequest[UiGrantRenewed]):
    """The request a UI client posts; only a connector serves it (ConnectorRenewUiGrantTool)."""
