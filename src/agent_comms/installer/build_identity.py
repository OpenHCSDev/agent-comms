"""Installed repository and interpreter identity, shared by proofs and close checks."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.probes.interpreter import (
    InterpreterBuild,
    InterpreterBuildProgram,
    ProjectFileBuildProgram,
    RecordedInterpreterBuild,
    RecordedProjectBuild,
)
from agent_comms.installer.runtime_record import RecordedResolution, RuntimePackage
from python_introspect.nominal.field_codec import GitCommitText, WireOmitDefault
from agent_comms.projects.git_errors import FailedGitCommand
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_name import RepositoryName

if TYPE_CHECKING:
    from agent_comms.planning.orders import MergedProblemOrder, Todo


class ProofBuildMismatchError(ValueError):
    """A retained proof does not identify the installed repositories and interpreter."""


class DeliveredCommitNotInstalledError(ValueError):
    """The installed repository does not contain the delivered change."""


class UninstalledRepositoryError(ValueError):
    """The checkout's repository is not carried by the recorded installation."""


class InstallationRun:
    """Whether a verified installation still needs its holder's application run."""

    def holder_runs(self) -> bool:
        return False


class CommitInstallation(DeclaredFamily, affix="CommitInstallation"):
    """Whether the installed build contains a set of delivered commits."""

    merged_state: ClassVar[str]

    @abstractmethod
    def require(self) -> None: ...

    @abstractmethod
    def after_merge(self, todo: Todo, merged: MergedProblemOrder) -> Todo: ...

    def awaits_holder(self, run: InstallationRun) -> bool:
        """Whether the merged order now waits on its holder rather than the teammate's install."""
        return False


class NoInstallOwedCommitInstallation(CommitInstallation, declared_name=None):
    """A merge has no remaining runtime-install step; actual presence is separate."""

    def awaits_holder(self, run: InstallationRun) -> bool:
        return run.holder_runs()

    def after_merge(self, todo: Todo, merged: MergedProblemOrder) -> Todo:
        return merged.closed_in(todo)


@dataclass(frozen=True)
class InstalledCommitInstallation(NoInstallOwedCommitInstallation):
    merged_state = "installed"

    def require(self) -> None:
        pass


@dataclass(frozen=True)
class UninstalledRepositoryCommitInstallation(NoInstallOwedCommitInstallation):
    """A repository the runtime never carries: its merge owes no install."""
    repository: RepositoryName
    merged_state = "no runtime install"

    def require(self) -> None:
        raise UninstalledRepositoryError(
            f"Repository {self.repository.to_wire()} is not carried by the runtime; "
            "record its checked source review instead of installed application evidence."
        )


class UninstalledCommitState(CommitInstallation, declared_name=None):
    """A commit installation state that marks merged orders waiting for install."""

    def after_merge(self, todo: Todo, merged: MergedProblemOrder) -> Todo:
        return merged.waiting_in(todo)


@dataclass(frozen=True)
class MissingCommitInstallation(UninstalledCommitState):
    commit: str
    installed: RecordedBuildIdentity
    merged_state = "waiting on install"

    def require(self) -> None:
        raise DeliveredCommitNotInstalledError(
            f"Delivered commit {self.commit} is not contained in installed {self.installed}."
        )


@dataclass(frozen=True)
class NoRuntimeCommitInstallation(UninstalledCommitState):
    """No runtime is installed on this home, so it contains no delivered commit."""
    merged_state = "no runtime installed"

    def require(self) -> None:
        raise DeliveredCommitNotInstalledError("No agent-comms runtime is installed on this home.")


@dataclass(frozen=True)
class UnreadableCheckoutCommitInstallation(UninstalledCommitState):
    """The order's check directory cannot be read by Git to verify installed ancestry."""
    directory: Path
    error: str
    merged_state = "checkout unreadable"

    def require(self) -> None:
        raise DeliveredCommitNotInstalledError(
            f"Cannot verify delivered commits in {self.directory}: {self.error}"
        )


class InstalledBuild(ABC):
    """The build this home runs, which the board reads merged orders against."""

    @abstractmethod
    def containing(self, commits: tuple[str, ...], directory: Path) -> CommitInstallation: ...

    def recorded_in(self, repos: Iterable[Repo]) -> tuple[tuple[Repo, RepositoryCommit], ...]:
        """Each given repository this build carries, with its recorded commit; none by default."""
        return ()

    def short_label(self) -> str:
        return "not installed"

    @classmethod
    def read(cls) -> InstalledBuild:
        """The current runtime pointer is the boundary: absent, nothing is installed."""
        if not LaunchRuntime.current_pointer().exists():
            return NoInstalledBuild()
        return RecordedBuildIdentity.installed()


@dataclass(frozen=True)
class NoInstalledBuild(InstalledBuild):
    def containing(self, commits: tuple[str, ...], directory: Path) -> CommitInstallation:
        try:
            repository = Repo.of(directory).github
        except FailedGitCommand as error:
            return UnreadableCheckoutCommitInstallation(directory, str(error))
        if not any(
            member.repository == repository
            for member in RuntimePackage.members_with(RuntimePackage)
        ):
            return UninstalledRepositoryCommitInstallation(repository)
        return NoRuntimeCommitInstallation()


@dataclass(frozen=True)
class RepositoryCommit:
    repository: RepositoryName
    commit: Annotated[str, GitCommitText]


class BuildIdentity(DeclaredFamily, affix="BuildIdentity"):
    @abstractmethod
    def recorded(self) -> RecordedBuildIdentity: ...

    def require_application(self) -> RecordedBuildIdentity:
        raise ProofBuildMismatchError("Observe the application build before recording its run.")

    @abstractmethod
    def installation(self, commits: tuple[str, ...], directory: Path) -> CommitInstallation: ...


@dataclass(frozen=True)
class UnrecordedBuildIdentity(BuildIdentity):
    def recorded(self) -> RecordedBuildIdentity:
        return RecordedBuildIdentity.installed().recorded()

    def installation(self, commits: tuple[str, ...], directory: Path) -> CommitInstallation:
        installed = RecordedBuildIdentity.installed()
        raise ProofBuildMismatchError(
            f"Proof build is unrecorded; installed {installed}; run and record a new proof."
        )


@dataclass(frozen=True)
class RecordedBuildIdentity(BuildIdentity, InstalledBuild):
    """Repository revisions and the interpreter observation owned by their runtime."""

    commits: tuple[RepositoryCommit, ...]
    interpreter: Annotated[
        RecordedInterpreterBuild | InterpreterBuild, WireOmitDefault()
    ] = field(default_factory=InterpreterBuild)

    def __str__(self) -> str:
        return ", ".join((
            *(f"{record.repository.to_wire()} {record.commit}" for record in self.commits),
            str(self.interpreter),
        ))

    def short_label(self) -> str:
        if not self.commits:
            return "installed (no recorded repos)"
        return ", ".join(f"{record.repository.name}@{record.commit[:9]}" for record in self.commits)

    def recorded(self) -> RecordedBuildIdentity:
        try:
            self.interpreter.require_recorded()
        except ValueError as error:
            raise ProofBuildMismatchError(
                f"Proof build {self} has no interpreter observation; run and record a new proof."
            ) from error
        return self

    def require_application(self) -> RecordedBuildIdentity:
        return self.recorded()

    @classmethod
    def installed(cls) -> RecordedBuildIdentity:
        return cls.at(LaunchRuntime.installed())

    @classmethod
    def at(cls, runtime: LaunchRuntime) -> RecordedBuildIdentity:
        """Read the selected build, never borrow the current pointer for a candidate."""
        runtime.require_available()
        resolution = RecordedResolution.at(runtime.prefix)
        return cls(
            tuple(
                RepositoryCommit(member.repository, GitCommitText.decode(member.commit(resolution)))
                for member in RuntimePackage.members_with(RuntimePackage)
            ),
            interpreter=resolution.interpreter,
        )

    @classmethod
    def observed_project(
        cls, repository: Repo, observed: RecordedProjectBuild,
    ) -> RecordedBuildIdentity:
        """Bind a project's own observation to the repository requesting installation evidence."""
        actual = Repo.repository_url(observed.project.repository)
        if actual != repository.github:
            raise ProofBuildMismatchError(
                f"Project observer reported {actual.to_wire()}, "
                f"expected {repository.github.to_wire()}."
            )
        return cls(
            (RepositoryCommit(actual, GitCommitText.decode(observed.project.revision)),),
            interpreter=observed.interpreter.require_recorded(),
        )

    def recorded_in(self, repos: Iterable[Repo]) -> tuple[tuple[Repo, RepositoryCommit], ...]:
        recorded = {record.repository: record for record in self.commits}
        return tuple((repo, recorded[repo.github]) for repo in repos if repo.github in recorded)

    def for_repository(self, repository: Repo) -> RepositoryCommit:
        try:
            return next(record for record in self.commits if record.repository == repository.github)
        except StopIteration as error:
            raise UninstalledRepositoryError(
                f"Repository {repository.github.to_wire()} at {repository.checkout} is not in installed {self}."
            ) from error

    def containing(self, commits: tuple[str, ...], directory: Path) -> CommitInstallation:
        """The first commit this build lacks, read against the checkout's installed revision."""
        try:
            repository = Repo.of(directory).github
            return next(
                (next((MissingCommitInstallation(commit, self) for commit in commits
                       if not Repo.descends(directory, commit, record.commit)),
                      InstalledCommitInstallation())
                 for record in self.commits if record.repository == repository),
                UninstalledRepositoryCommitInstallation(repository),
            )
        except FailedGitCommand as error:
            return UnreadableCheckoutCommitInstallation(directory, str(error))

    def contains(self, commit: str, directory: Path) -> bool:
        """Prove ancestry against this checkout's installed repository, not its current head."""
        recorded = self.for_repository(Repo.of(directory))
        return Repo.descends(directory, commit, recorded.commit)

    def installation(self, commits: tuple[str, ...], directory: Path) -> CommitInstallation:
        self.recorded()
        installed = self.installed().recorded()
        if self != installed:
            raise ProofBuildMismatchError(
                f"Proof build {self} differs from installed {installed}; run the proof again."
            )
        return installed.containing(commits, directory)


class ApplicationTarget(DeclaredFamily, affix="ApplicationTarget"):
    """Where the recorded application ran, separate from its earlier source proof."""

    @abstractmethod
    def observe(self, repository: Repo) -> RecordedBuildIdentity: ...


@dataclass(frozen=True)
class RuntimeApplicationTarget(ApplicationTarget):
    """The installed Core stack; foreign projects must name their own target."""

    def observe(self, repository: Repo) -> RecordedBuildIdentity:
        runtime = LaunchRuntime.installed()
        build = RecordedBuildIdentity.at(runtime).recorded()
        build.for_repository(repository)
        with InstallCommands() as commands:
            output = commands.run(
                runtime.interpreter, *InterpreterBuildProgram().entry(),
                cwd=repository.checkout,
            )
        actual = RecordedInterpreterBuild.model_validate_json(output)
        if not build.interpreter.matches(actual):
            raise ProofBuildMismatchError(
                f"Installed interpreter {build.interpreter} differs from observed {actual}."
            )
        return build


@dataclass(frozen=True)
class PythonProjectApplicationTarget(ApplicationTarget):
    """Observe a pinned project interpreter with its own manifest provider."""

    python: Path
    provider: Path

    def observe(self, repository: Repo) -> RecordedBuildIdentity:
        with InstallCommands() as commands:
            output = commands.run(
                self.python, *ProjectFileBuildProgram(self.provider).entry(),
                cwd=repository.checkout,
            )
        observed = RecordedProjectBuild.model_validate_json(output)
        pinned = LaunchRuntime.at_prefix(observed.project.prefix).interpreter
        if self.python != pinned:
            raise ProofBuildMismatchError(
                f"Application target {self.python} is not pinned to observed {pinned}."
            )
        if observed.interpreter.invoked != self.python:
            raise ProofBuildMismatchError(
                f"Application target {self.python} invoked {observed.interpreter.invoked}."
            )
        return RecordedBuildIdentity.observed_project(repository, observed)
