from __future__ import annotations

from dataclasses import dataclass

from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.cli_verbs.register_repositories import RepositoriesResult


@dataclass(frozen=True, kw_only=True)
class RepositoriesCliCommand(CliCommand[RepositoriesResult]):
    """The team project's own checkouts: reading one needs no allocation, writing one does."""

    help = "List the registered repositories and the checkout the team reads them from"

    def apply(self, ctx: CliBus) -> RepositoriesResult:
        project = ctx.registry.snapshot().team_project.require()
        return RepositoriesResult(project.repos)
