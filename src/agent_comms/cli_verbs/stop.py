from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.cli_support.thread_lifecycle import OwnerLifecycleControlCliCommand
from agent_comms.cli_verbs.cli_commands import ThreadStoppedResult


@dataclass(frozen=True, kw_only=True)
class StopCliCommand(OwnerLifecycleControlCliCommand[ThreadStoppedResult]):
    help = "Stop process"
    menu_label = "Stop"

    @classmethod
    def apply_together(cls, ctx: CliBus, commands: tuple[Self, ...]) -> tuple[ThreadStoppedResult, ...]:
        """Every selected owner shares one signal pass and one grace period."""
        ctx.owners.stop(*(command.name for command in commands))
        return tuple(ThreadStoppedResult(command.name) for command in commands)
