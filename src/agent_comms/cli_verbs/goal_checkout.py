from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import Argument

from agent_comms.cli_support.checkout_grant import (
    CheckoutGrant,
    GoalCheckoutGrant,
    PreparedCheckoutCliCommand,
)
from agent_comms.cli_verbs.cli_verb import CliBus
from agent_comms.projects.checkout_allocations import GoalCheckoutAllocation, StorageRule
from agent_comms.projects.repository_sources import RepositorySource
from agent_comms.registry.threads import Thread


@dataclass(frozen=True, kw_only=True)
class GoalCheckoutCliCommand(PreparedCheckoutCliCommand, declared_name=GoalCheckoutAllocation.verb):
    help = "Create, repair or remove an isolated repository checkout for your own goal"
    repository: Annotated[
        RepositorySource,
        Argument(flags=("repository",), options={
            "metavar": f"PATH|{RepositorySource.github_form}",
            "help": RepositorySource.description,
        }),
    ]

    def grant(self, ctx: CliBus, thread: Thread) -> CheckoutGrant:
        return GoalCheckoutGrant(thread, thread.goal.require())

    def source(self, ctx: CliBus, thread: Thread) -> RepositorySource:
        return self.repository

    def declared_destination(self, rule: StorageRule, thread: Thread) -> Path:
        return rule.repository_checkout(rule.roots_of(thread), thread.goal.require().id,
                                        self.repository.github)
