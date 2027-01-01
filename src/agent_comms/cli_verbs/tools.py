from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument, FieldCodec, Normalize

from agent_comms.cli_verbs.cli_result import ToolCatalogResult
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.transport.tool_caller import NoThreadCaller, ThreadCaller
from agent_comms.transport.tool_declaration import NativeRequestTools


@dataclass(frozen=True, kw_only=True)
class ToolsCliCommand(CliCommand):
    help = "Emit the shared adapter tool catalog"
    name: Annotated[
        ThreadCaller | NoThreadCaller,
        Normalize(FieldCodec.encode),
        Argument(flags=("--name",), options={"type": ThreadCaller, "help": "Calling thread"}),
    ] = NoThreadCaller()

    def apply(self, ctx: CliBus) -> ToolCatalogResult:
        return self.name.catalog(ctx, NativeRequestTools.catalog)
