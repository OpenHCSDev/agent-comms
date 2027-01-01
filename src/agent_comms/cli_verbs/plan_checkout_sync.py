from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import HomeCheckoutCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.projects.checkout_publication import PreservedCheckoutSync


@dataclass(frozen=True)
class PlannedCheckoutSyncResult(CliResult):
    update: PreservedCheckoutSync


@dataclass(frozen=True, kw_only=True)
class PlanCheckoutSyncCliCommand(HomeCheckoutCliCommand, declared_name="plan-checkout-sync"):
    help = "Capture a preserved Git transfer without changing checkout files or refs"

    preservation: str
    paths: Annotated[tuple[Path, ...], Argument(options={"nargs": "+"})]

    def apply(self, ctx: CliBus) -> PlannedCheckoutSyncResult:
        _, checkout = self.home(ctx)
        return PlannedCheckoutSyncResult(
            PreservedCheckoutSync.capture(checkout, self.preservation, self.paths))
