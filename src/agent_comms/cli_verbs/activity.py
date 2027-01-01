from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_verbs.cli_commands import ActivitySetResult, NamedTargetCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.registry.activity import ActivityState


@dataclass(frozen=True, kw_only=True)
class ActivityCliCommand(NamedTargetCliCommand):
    help = "Publish current thread activity"
    state: Annotated[
        ActivityState,
        Argument(flags=("--state",)),
    ]
    detail: Annotated[str, Argument(flags=("--detail",))] = ""

    def apply(self, ctx: CliBus) -> CliResult:
        ctx.agents.set_activity(self.name, self.state, self.detail)
        return ActivitySetResult(self.name, self.state.value)
