from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from python_introspect.nominal.field_codec import AbsolutePathText, Argument

from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import RootCliCommand
from agent_comms.projects.repo import Repo
from agent_comms.registry.registration import Registration
from agent_comms.storage.locked_store import RegistryFile
from agent_comms.team.config import AdditionalRepositories


@dataclass(frozen=True)
class RepositoriesResult(CliResult):
    repositories: tuple[Repo, ...]


@dataclass(frozen=True, kw_only=True)
class RegisterRepositoriesCliCommand(
    RootCliCommand[RepositoriesResult], declared_name="register-repositories"
):
    """Register real checkout/source bindings without installing a runtime."""

    help = "Register checkouts without removing the project's existing repositories"
    checkouts: Annotated[
        tuple[Annotated[Path, AbsolutePathText], ...],
        Argument(options={"nargs": "+", "help": "Repository checkouts to register"}),
    ]
    source_root: Annotated[
        str,
        Argument(
            flags=("--source-root",),
            options={"help": "Python source directory within each checkout"},
        ),
    ] = Repo.default_source

    def answer(self, root: Path) -> RepositoriesResult:
        repositories = tuple(
            Repo.from_origin(checkout, source=self.source_root)
            for checkout in self.checkouts
        )
        project = Registration(RegistryFile.path_in(root)).configure_team_project(
            AdditionalRepositories(repositories)
        )
        return RepositoriesResult(project.registered_repos())
