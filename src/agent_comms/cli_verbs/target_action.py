from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Annotated

from pydantic import JsonValue
from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import TargetArguments
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.messaging.channel_targets import CommandTarget
from agent_comms.registry.threads import ShellAuthority


@dataclass(frozen=True, kw_only=True)
class TargetActionCliCommand(TargetArguments, declared_name="target-action"):
    help = "Execute a declared operation against its current target"
    operation: Annotated[str, Argument(flags=("--operation",))]
    arguments: Annotated[
        dict[str, JsonValue],
        Argument(
            flags=("--arguments",)
        ),
    ] = dataclasses.field(default_factory=dict)
    confirmed: Annotated[bool, Argument(flags=("--confirmed",))] = (
        False
    )

    def apply(self, ctx: CliBus) -> CliResult:
        declaration = CliCommand.member_named(self.operation)
        return declaration.execute_target(
            ctx, declaration.selected_targets(CommandTarget.arguments(self.target, self.project)), self.arguments,
            authority=ShellAuthority(), confirmed=self.confirmed, channel=self.channel, project=self.project)
