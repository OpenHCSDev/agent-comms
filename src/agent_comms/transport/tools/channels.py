"""The channel listing: the named tag views and their member threads.

`CommsChannelsTool` is a read whose reply is `ChannelListing`; both live here because the
listing is this read's only publication.
"""

from __future__ import annotations

from dataclasses import dataclass

from agent_comms.transport.bus_context import BusContext
from agent_comms.transport.tool_caller import ToolCaller
from agent_comms.transport.tool_request import (
    ChannelsArea,
    NativeToolRequest,
    ReadTool,
    ShortListed,
)
from agent_comms.transport.tools.commands import ChannelListing


@dataclass(frozen=True, kw_only=True)
class CommsChannelsTool(ChannelsArea, ShortListed, ReadTool, NativeToolRequest):
    label = "List channels"
    description = "List named tag views and their current member threads; #any includes everyone."

    def apply(self, comms: BusContext, caller: ToolCaller) -> ChannelListing:
        catalog = comms.channels.catalog.read()
        return ChannelListing(comms.views.channel_views(), tuple(catalog.saved_views.values()),
                              catalog.list_order)
