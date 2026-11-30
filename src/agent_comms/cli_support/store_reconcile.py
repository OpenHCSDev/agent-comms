from __future__ import annotations

from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path

from agent_comms.cli_verbs.reply_output import ReplyOutput
from agent_comms.cli_verbs.cli_verb import BusOpener, CliBus, CliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.installer.active_route import CommsRoute


@dataclass(frozen=True, kw_only=True)
class StoreReconcileCliCommand[Answer: CliResult](CliCommand[Answer]):
    """Every declared store whose schema differs from this runtime's declarations; each
    member says what it does with one."""

    @abstractmethod
    def answer(self, root: Path) -> Answer:
        """This operation's result from the files declared under the root."""

    def apply(self, ctx: CliBus) -> Answer:
        return self.answer(ctx.root)

    def execute(self, route: CommsRoute, output: ReplyOutput, open_bus: BusOpener) -> int:
        """Reconciliation reads its declared files before opening runtime consumers."""
        return self.answer(route.root).write(output)
