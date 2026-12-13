"""Mint a one-use inbox watch URL for an external thread via the running connector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, cast

from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.comms import Comms
from agent_comms.nominal.field_codec import Argument, FieldCodec, Normalize
from agent_comms.transport.served_tools.watch import CommsWatchTool
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.watch_url import InboxWatchUrl


@dataclass(frozen=True, kw_only=True)
class WatchCliCommand(CliCommand[InboxWatchUrl]):
    help = "Mint a one-use inbox watch URL for an external thread via the running connector"
    caller: Annotated[
        ThreadCaller,
        Normalize(FieldCodec.encode),
        Argument(
            flags=("--from",),
            options={"type": ThreadCaller, "help": "External thread to mint a watch URL for"},
        ),
    ]

    def apply(self, ctx: CliBus) -> InboxWatchUrl:
        return CommsWatchTool().apply(cast(Comms, ctx), self.caller)
