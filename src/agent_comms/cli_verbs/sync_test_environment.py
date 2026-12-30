"""The supported declaration-driven repository test environment operation."""

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.cli_verbs.cli_verb import CliBus, CliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.runtime_home import RuntimeHome
from python_introspect.nominal.field_codec import (
    Argument,
    FieldCodec,
    Normalize,
    PathText,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_environment import RepositoryEnvironment
from agent_comms.transport.tool_caller import ThreadCaller
import os
import tomllib
from dataclasses import field
import json
import tempfile
from agent_comms.execution.runtime_processes import RuntimeProcesses
from agent_comms.execution.test_lease import LeaseStart, TestLease
from python_introspect.nominal.field_codec import Id128
from agent_comms.storage.store_files import AtomicFile
from python_introspect.nominal.text_digest import TextDigest

class RetainedEnvironmentId(Id128):
    """One retained test-environment snapshot."""
@dataclass(frozen=True, kw_only=True)
class TestEnvironmentDependencies:
    """The explicitly selected project extras and dependency groups, not all of them."""

    __test__ = False

    extras: Annotated[tuple[str, ...], Argument(options={"nargs": "*"})] = ()
    groups: Annotated[tuple[str, ...], Argument(options={"nargs": "*"})] = ()

    def uv_arguments(self) -> tuple[str, ...]:
        return (
            "--no-default-groups",
            *(argument for extra in self.extras for argument in ("--extra", extra)),
            *(argument for group in self.groups for argument in ("--group", group)),
        )

    def require_plain_requirements(self) -> None:
        if self.extras or self.groups:
            raise ValueError("Extras and dependency groups require a locked pyproject.toml")
@dataclass(frozen=True)
class DeclaredTestEnvironment:
    checkout: Checkout
    requirements: Path

    @classmethod
    def selected(
        cls, checkout: Checkout, declaration: Path,
        *, dependencies: TestEnvironmentDependencies = TestEnvironmentDependencies(),
    ) -> DeclaredTestEnvironment:
        """Decode the external declaration format once, before synchronization."""
        if declaration.name == "pyproject.toml":
            return LockedProjectTestEnvironment(checkout, declaration, dependencies=dependencies)
        dependencies.require_plain_requirements()
        return cls(checkout, declaration)

    def dependency_selection(self) -> TestEnvironmentDependencies:
        return TestEnvironmentDependencies()

    @property
    def environment(self) -> RepositoryEnvironment:
        return RepositoryEnvironment.of(self.checkout.path)

    def committed(self, path: Path) -> tuple[Path, str, str]:
        """The exact committed input, never a guessed file in another worktree."""
        checkout = self.checkout.resolved(strict=True).path
        declaration = (checkout / path).resolve(strict=True)
        if not declaration.is_relative_to(checkout):
            raise ValueError(f"Declaration {declaration} escapes {checkout}")
        relative = declaration.relative_to(checkout).as_posix()
        revision = Repo.git(checkout, "rev-parse", "HEAD").strip()
        committed = Repo.git(checkout, "show", f"{revision}:{relative}")
        content = declaration.read_bytes()
        if content != committed.encode("utf-8"):
            raise ValueError(f"Commit {relative} before syncing the shared environment")
        return declaration, revision, TextDigest.hex_of(content)

    def source(self) -> tuple[Path, str, str]:
        return self.committed(self.requirements)

    def require_unused(self) -> None:
        prefix = self.environment.prefix
        if prefix.resolve() != prefix:
            raise ValueError(f"Test environment {prefix} must be a physical prefix, not a symlink")
        if LaunchRuntime.running().prefix == prefix:
            raise ValueError(f"Run this operation outside {prefix}; it would replace its own packages")
        observed = RuntimeProcesses.under(prefix)
        held = tuple(line for outcome in observed.outcomes
                     if any(path.is_relative_to(prefix) for path in outcome.held_paths())
                     for line in (outcome.line(),))
        if held or observed.unread():
            raise ValueError(f"Test environment {prefix} is in use or unreadable: "
                             + "; ".join((*held, *observed.unread())))

    def resolve(self, commands: InstallCommands, uv: Path, python: Path, directory: Path) -> Path:
        lock = directory / "requirements.lock"
        commands.run(uv, "pip", "compile", self.checkout.path / self.requirements,
                     "--python", python, "--generate-hashes", "--output-file", lock,
                     cwd=self.checkout.path)
        return lock

    def install(self, commands: InstallCommands, uv: Path, python: Path, lock: Path) -> None:
        runtime = LaunchRuntime.at_prefix(self.environment.prefix)
        commands.run(uv, "venv", "--python", python, "--allow-existing", runtime.prefix,
                     cwd=self.checkout.path)
        commands.run(uv, "pip", "sync", "--python", runtime.interpreter,
                     "--require-hashes", lock, cwd=self.checkout.path)

    def retain_installed(self, commands: InstallCommands, uv: Path) -> str:
        """Keep original installed sources and the last receipt before any replacement."""
        environment = self.environment
        if not environment.prefix.exists():
            return ""
        runtime = LaunchRuntime.at_prefix(environment.prefix)
        sources = commands.run(uv, "pip", "freeze", "--python", runtime.interpreter,
                               cwd=self.checkout.path)
        packages = commands.run(uv, "pip", "list", "--python", runtime.interpreter,
                                "--format", "json", cwd=self.checkout.path)
        receipt = (environment.declaration_record.read_text()
                   if environment.declaration_record.exists() else "")
        retained = environment.history / f"{RetainedEnvironmentId.mint()}.json"
        AtomicFile(retained).write_text(json.dumps({"prefix": str(runtime.prefix),
            "sources": sources, "packages": json.loads(packages), "receipt": receipt}, indent=2) + "\n")
        return str(retained)

    def sync(self, commands: InstallCommands, uv: Path, python: Path,
             *, start: LeaseStart = TestLease.default_start) -> dict[str, object]:
        declaration, revision, digest = self.source()
        environment = self.environment
        with TestLease.current().held(start):
            self.require_unused()
            with tempfile.TemporaryDirectory(dir=environment.common, prefix="test-environment-") as temporary:
                lock = self.resolve(commands, uv, python, Path(temporary))
                if self.source() != (declaration, revision, digest):
                    raise ValueError("The declaration changed during resolution; sync did not run")
                previous = self.retain_installed(commands, uv)
                self.require_unused()
                record = {"checkout": str(self.checkout.resolved().path), "commit": revision,
                          "requirements": str(declaration), "sha256": digest,
                          "prefix": str(environment.prefix), "python": str(python),
                          "lock": lock.read_text(), "previous": previous, "completed": False,
                          "dependencies": FieldCodec.encode(
                              self.dependency_selection(), TestEnvironmentDependencies)}
                publication = AtomicFile(environment.declaration_record)
                publication.write_text(json.dumps(record, indent=2) + "\n")
                self.install(commands, uv, python, lock)
                commands.run(uv, "pip", "check", "--python",
                             LaunchRuntime.at_prefix(environment.prefix).interpreter,
                             cwd=self.checkout.path)
                if self.source() != (declaration, revision, digest):
                    raise ValueError("The declaration changed during installation; inspect the incomplete receipt")
                record["completed"] = True
                publication.write_text(json.dumps(record, indent=2) + "\n")
                return record
@dataclass(frozen=True)
class LockedProjectTestEnvironment(DeclaredTestEnvironment):
    """The committed project and uv lock own the explicitly selected install."""

    dependencies: TestEnvironmentDependencies = field(
        default_factory=TestEnvironmentDependencies, kw_only=True,
    )

    def dependency_selection(self) -> TestEnvironmentDependencies:
        return self.dependencies

    def source(self) -> tuple[Path, str, str]:
        declaration, revision, digest = super().source()
        _, lock_revision, lock_digest = self.committed(self.requirements.with_name("uv.lock"))
        if lock_revision != revision:
            raise ValueError("The project declaration and lock changed revisions during capture")
        if Repo.git(self.checkout.path, "status", "--porcelain", "--untracked-files=no").strip():
            raise ValueError("Commit the project source before syncing the test environment.")
        return declaration, revision, TextDigest.hex_of(digest + lock_digest)

    def resolve(self, commands: InstallCommands, uv: Path, python: Path, directory: Path) -> Path:
        declaration, _, _ = self.source()
        commands.run(uv, "lock", "--check", "--project", declaration.parent,
                     "--python", python, cwd=self.checkout.path)
        lock = directory / "uv.lock"
        lock.write_bytes(declaration.with_name("uv.lock").read_bytes())
        return lock

    def install(self, commands: InstallCommands, uv: Path, python: Path, lock: Path) -> None:
        declaration, _, _ = self.source()
        project = tomllib.loads(declaration.read_text())["project"]["name"]
        # Rebuild self even when an old editable install's version still agrees.
        commands.run(uv, "sync", "--project", declaration.parent, "--locked",
                     *self.dependencies.uv_arguments(), "--reinstall-package", project,
                     "--python", python, cwd=self.checkout.path,
                     env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(self.environment.prefix)})



@dataclass(frozen=True)
class SyncedTestEnvironmentResult(CliResult):
    declaration: dict[str, object]


@dataclass(frozen=True, kw_only=True)
class SyncTestEnvironmentCliCommand(
    TestEnvironmentDependencies, CliCommand, declared_name=RepositoryEnvironment.sync_verb,
):
    help = "Sync a shared test prefix from committed requirements or a locked pyproject.toml"
    caller: Annotated[ThreadCaller, Normalize(FieldCodec.encode),
                      Argument(flags=("--from",), options={"type": ThreadCaller})]
    checkout: Annotated[Path, PathText, Argument(flags=("--checkout",))]
    requirements: Annotated[Path, PathText, Argument(flags=("--requirements",))]
    project_thread: Annotated[str, Argument(flags=("--project-thread",))]

    def apply(self, ctx: CliBus) -> SyncedTestEnvironmentResult:
        ctx.registry.require(self.caller.own_thread())
        checkout = Checkout.checked(self.checkout)
        project = ctx.registry.require(self.project_thread).worktree
        if (checkout.common_dir != project.common_dir and
                Repo.from_origin(checkout.path).github not in
                ctx.registry.snapshot().team_project.repository_names()):
            raise ValueError(f"{checkout.path} is not a worktree of {self.project_thread}'s repository")
        ctx.registry.storage_rule.require_floor()
        with InstallCommands() as commands:
            record = DeclaredTestEnvironment.selected(
                checkout, self.requirements, dependencies=self,
            ).sync(commands, RuntimeHome.uv_path(Path.home()), LaunchRuntime.running().interpreter)
        return SyncedTestEnvironmentResult(record)
