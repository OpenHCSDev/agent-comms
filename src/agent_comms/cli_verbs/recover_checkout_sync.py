"""Read-only confirmation of a Git transition whose original postcheck failed."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.command_mixins import HomeCheckoutCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.projects.checkout_publication import (
    CheckoutEdits,
    CheckoutSyncReceipt,
    PreservedCheckoutSync,
)


@dataclass(frozen=True)
class RecoveredCheckoutResult(CliResult):
    receipt: CheckoutSyncReceipt


@dataclass(frozen=True, kw_only=True)
class RecoverCheckoutSyncCliCommand(HomeCheckoutCliCommand, declared_name="recover-checkout-sync"):
    help = "Verify an already-executed preserved transition without fetching or changing Git state"

    update: Annotated[PreservedCheckoutSync, Argument(options={
        "help": "The original reviewed JSON preserved update, never a replacement plan",
        "type": json.loads,
    })]
    retained: Annotated[CheckoutEdits, Argument(options={
        "help": "Original unrelated tracked hashes and reviewed untracked witnesses from retained evidence",
        "type": json.loads,
    })]

    def apply(self, ctx: CliBus) -> RecoveredCheckoutResult:
        _, checkout = self.home(ctx)
        return RecoveredCheckoutResult(self.update.recover(checkout, self.retained))
