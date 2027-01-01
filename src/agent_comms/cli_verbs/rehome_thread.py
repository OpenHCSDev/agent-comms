from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import (
    ConversationLimitsCliCommand,
    RunningSessionCliCommand,
)
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus


@dataclass(frozen=True, kw_only=True)
class RehomeThreadCliCommand(
    RunningSessionCliCommand, ConversationLimitsCliCommand, declared_name="rehome-thread",
):
    help = ("Move an existing teammate from its harness onto native Pi, keeping its birth, goal, "
            "orders and inbox; retires the harness's bridge for that session")
    name: Annotated[
        str,
        Argument(flags=("--name",), options={"help": "The existing agent-comms thread to move"}),
    ]

    def apply(self, ctx: CliBus) -> CliResult:
        worktree = ctx.registry.require(self.name).worktree
        return ctx.threads.rehome_thread(
            self.history(Path(worktree)), name=self.name, limits=self.limits)
