"""Tool invocation and the protocol reply shared by coding tools and the CLI."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import JsonValue

from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.comms import Comms
from agent_comms.transport.tool_caller import ToolCaller
from agent_comms.transport.tool_request import ServedRequest


@dataclass(frozen=True)
class ToolReplyResult(CliResult):
    """The tool protocol's own reply, the one every adapter receives, written unwrapped."""

    reply: dict[str, JsonValue]

    def to_wire(self) -> dict[str, JsonValue]:
        return self.reply


def invoke_tool(
    comms: Comms, name: str, arguments: Mapping[str, object], *, caller: ToolCaller
) -> dict[str, JsonValue]:
    return ServedRequest.member_named(name).invoke(comms, arguments, caller=caller)
