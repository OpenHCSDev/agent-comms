from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.checkout_grant import (
    CheckoutGrant,
    OrderCheckoutGrant,
    PreparedCheckoutCliCommand,
)
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.projects.checkout_allocations import (
    GoalCheckoutAllocation,
    OrderCheckoutAllocation,
    StorageRule,
)
from agent_comms.projects.repository_sources import LocalRepositorySource, RepositorySource
from agent_comms.registry.threads import Thread


@dataclass(frozen=True, kw_only=True)
class CheckoutCliCommand(PreparedCheckoutCliCommand,
                         declared_name=OrderCheckoutAllocation.verb):
    help = "Create, repair, transfer or remove an owned problem checkout with its pinned submodules"
    problem: Annotated[
        str,
        Argument(flags=("problem",), options={
            "metavar": "PROBLEM",
            "help": f"Assigned Todo ID. Use {GoalCheckoutAllocation.verb} for an independent goal.",
        }),
    ]

    def grant(self, ctx: CliBus, thread: Thread) -> CheckoutGrant:
        return OrderCheckoutGrant(thread, ctx.goals.todos.get(self.problem))

    def source(self, ctx: CliBus, thread: Thread) -> RepositorySource:
        return LocalRepositorySource(ctx.goals.todos.get(self.problem).repository)

    def declared_destination(self, rule: StorageRule, thread: Thread) -> Path:
        return rule.order_checkout(rule.roots_of(thread), self.problem)
