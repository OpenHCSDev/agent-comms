from __future__ import annotations

import dataclasses
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from metaclass_registry.declared_family import verified_module_name
from python_introspect.nominal.field_codec import Argument, FieldCodec, Normalize

from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.transport.tool_caller import NoThreadCaller, ThreadCaller
from agent_comms.transport.tool_invocation import ToolReplyResult, invoke_tool


@dataclass(frozen=True, kw_only=True)
class InvokeCliCommand(CliCommand[ToolReplyResult], declared_name="tool"):
    help = "Invoke one declared adapter tool, as --from THREAD when given"
    caller: Annotated[
        ThreadCaller | NoThreadCaller,
        Normalize(FieldCodec.encode),
        Argument(
            flags=("--from",),
            options={"type": ThreadCaller, "help": "Calling thread; omit for tools that need no thread"},
        ),
    ] = NoThreadCaller()
    tool: Annotated[str, Argument(flags=("--tool",))]
    arguments: Annotated[
        dict[str, object],
        Argument(
            flags=("--arguments",),
            options={"help": "Tool arguments as a JSON object"},
        ),
    ] = dataclasses.field(default_factory=dict)

    def argv(self, root: Path) -> tuple[str, ...]:
        """The CLI boundary owns its module, grammar and argument serialization."""
        return (sys.executable, '-m', verified_module_name('agent_comms.cli'), '--root', str(root),
                self.declared_name, *self.caller.from_flag(), '--tool', self.tool,
                '--arguments', json.dumps(self.arguments))

    def apply(self, ctx: CliBus) -> ToolReplyResult:
        return ToolReplyResult(invoke_tool(ctx, self.tool, self.arguments, caller=self.caller))
