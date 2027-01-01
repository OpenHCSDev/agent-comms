"""Mint a one-use inbox watch URL for an external thread via the running connector."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, cast

from python_introspect.nominal.field_codec import (
    Argument,
    FieldCodec,
    Normalize,
    WireTransient,
)

from agent_comms.cli_bridges.inbox_watch_client import run_watch_url as run_watch_url
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.comms import Comms, client_wire
from agent_comms.host_services import ServiceNotServingError
from agent_comms.host_services.connector import SystemdConnectorService
from agent_comms.installer.active_route import ActiveRoute
from agent_comms.registry.threads import ExternalThread
from agent_comms.transport.tool_caller import ThreadCaller, ToolCaller
from agent_comms.transport.tool_request import (
    ConnectorService,
    MessagesArea,
    NoConnectorService,
    ServedByConnector,
    ThreadServedRequest,
)
from agent_comms.transport.watch_url import InboxWatchUrl
from agent_comms_hooks import ToolRefusedError


class LocalConnectorWatchService(NoConnectorService):
    """CLI fallback: ask the running local connector for a one-use inbox watch URL."""

    def watch_url(self, thread: str, root: Path) -> InboxWatchUrl:
        try:
            return SystemdConnectorService.for_root(root).watch_url(
                thread, tool_name=CommsWatchTool.declared_name,
            )
        except ServiceNotServingError as error:
            raise ToolRefusedError(str(error)) from error


@dataclass(frozen=True, kw_only=True)
class CommsWatchTool(
    ServedByConnector, MessagesArea, ThreadServedRequest[InboxWatchUrl, Comms],
):
    label = "Watch Inbox"
    description = (
        "Get a one-use wss:// URL that pushes your inbox, so a message wakes this session. Open it "
        "at once by running agent-comms-inbox-watch URL under your Monitor tool, with the longest "
        "timeout; from an agent-comms checkout, uv run --locked --no-dev agent-comms-inbox-watch URL. "
        "Local sessions whose MCP link dropped after a reinstall can mint and open one through the "
        "CLI with agent-comms watch --from THREAD or agent-comms-inbox-watch --from THREAD. "
        "Reading your inbox is not this: only a running watch wakes you. Each message "
        "arrives as an event naming a file to read, and your thread shows as bridged while it runs. "
        "The URL expires in a minute. When the Monitor expires or the watch says it ended, call "
        "this again. Never post the URL anywhere."
    )
    handshake = (
        "Connecting under a name is not done until your inbox watch is open, exactly as a local "
        "session's bridge is: call comms_watch and at once run the URL it returns with "
        "agent-comms-inbox-watch under your Monitor tool (longest timeout), and open it again "
        "whenever it ends. While it runs your thread shows bridged and each message wakes you; "
        "without it you show 'no bridge' whenever you are idle and nothing reaches you."
    )
    service: Annotated[ConnectorService, WireTransient()] = field(
        default_factory=LocalConnectorWatchService, compare=False,
    )

    @classmethod
    def offered_to(cls, grant: ToolCaller) -> bool:
        return bool(grant.from_flag())

    def apply(self, comms: Comms, caller: ThreadCaller) -> InboxWatchUrl:
        name = caller.identity(comms).name
        comms.registry.require_member(name, ExternalThread)
        return self.service.watch_url(name, comms.root)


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


def watch_thread_url(thread: str, *roots: Path) -> str:
    root = roots[0] if roots else ActiveRoute.published_launch().path
    with client_wire(root) as comms:
        return CommsWatchTool().apply(comms, ThreadCaller(thread)).url
