from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import HomeCheckoutCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.projects.checkout_publication import (
    CheckoutSync,
    CheckoutSyncReceipt,
    FastForwardCheckoutSync,
)


@dataclass(frozen=True)
class SyncedCheckoutResult(CliResult):
    receipt: CheckoutSyncReceipt


@dataclass(frozen=True, kw_only=True)
class SyncCheckoutCliCommand(HomeCheckoutCliCommand, declared_name="sync-checkout"):
    help = "Fast-forward the explicit publication checkout with a declared update plan"

    update: Annotated[CheckoutSync, Argument(options={
        "help": "JSON checkout update returned by plan-checkout-sync",
        "type": json.loads,
    })] = field(default_factory=FastForwardCheckoutSync)

    def apply(self, ctx: CliBus) -> SyncedCheckoutResult:
        _, checkout = self.home(ctx)
        ctx.registry.storage_rule.require_floor()
        return SyncedCheckoutResult(checkout.sync(self.update))
