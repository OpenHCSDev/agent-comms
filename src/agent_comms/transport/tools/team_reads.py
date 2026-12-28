"""Team-board read declarations, separated from core display reads so clients never load
``team_hud_records`` / ``planning.orders`` until the Team page opens."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from agent_comms.nominal.field_codec import OrderId
from agent_comms.registry.thread_identity import ThreadIncarnation
from agent_comms.team.board_actions import BoardActionApplied, BoardActionOffer
from agent_comms.team.team_hud_records import TeammateDetail
from agent_comms.transport.request import ReadRequest, ToolRequest, tool_field


@dataclass(frozen=True, kw_only=True)
class TeammateRead(ReadRequest[TeammateDetail], declared_name="comms_team_unit"):
    """One unit's card on a teammate's published frame, expanded with its orders' bounded
    instructions, stories, commits and activity. The held incarnations and orders select the
    exact card and witness it; they are never whose authority the read runs under."""

    label = "Teammate details"
    description = (
        "Expand one teammate's card on a published board frame: its orders' "
        "instructions, stories, commits, and recent activity. "
        "Refuses when either thread or the teammate's assignment changed."
    )
    frame_owner: Annotated[
        ThreadIncarnation, *tool_field("Teammate whose published frame shows the card")
    ]
    unit: Annotated[ThreadIncarnation, *tool_field("Teammate shown on that card")]
    orders: Annotated[tuple[OrderId, ...], *tool_field("The card's orders, exactly as published")]


@dataclass(frozen=True, kw_only=True)
class CommsBoardActionTool(ToolRequest[BoardActionApplied]):
    """Apply one declaration-bound action from the selected recipient's Team board."""

    label = "Apply board action"
    description = "Apply one declaration-bound action from the selected recipient's Team board."
    offer: Annotated[BoardActionOffer, *tool_field("The exact action offered by the board row")]
