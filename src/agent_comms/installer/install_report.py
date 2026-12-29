"""Terminal install report and upgrade execution inside the built target runtime."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from traceback import extract_tb

from metaclass_registry.mro_dispatch import MroDispatch, handles

import agent_comms
from agent_comms.cli_bridges.bridge_pause import SessionBridgeResumes
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.installer.interpreter_operation import (
    FailureReportPublicationPhase,
    FinishedReportPublicationPhase,
    InstallClock,
    PhaseTiming,
    TreeClosePhase,
)
from agent_comms.installer.launch import InstallRun
from agent_comms.installer.probes.harnesses import HarnessesProbe, InstallResult
from agent_comms.installer.publication import RuntimePublication
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.installer.reporting import (
    FailedInstall,
    InstallOutcome,
    ReportPublication,
    RootWriter,
    UnattemptedPublication,
    UnfinishedInstall,
    UnpostedWriter,
)
from agent_comms.installer.runtime_record import CorePackage
from agent_comms.installer.upgrade import TargetTree, upgrade
from agent_comms.installer.upgrade_phases import OwnersStopped, Stack
from agent_comms.installer.upgrade_records import (
    FinishedInstall,
    InstalledUpgrade,
    LiveRun,
    ObservedInstall,
    RehearsedUpgrade,
)
from agent_comms.projects.repo import Repo


@dataclass
class InstallReport(MroDispatch):
    """The operation owns one terminal report, after its resources have closed."""

    writer: RootWriter = field(default_factory=UnpostedWriter)
    announcement: ReportPublication = field(default_factory=UnattemptedPublication, init=False)
    outcome: InstallOutcome = field(default_factory=UnfinishedInstall, init=False)
    bridges: SessionBridgeResumes = field(default_factory=SessionBridgeResumes, init=False)
    owners: OwnersStopped = field(default_factory=OwnersStopped, init=False)
    inherited_phases: list[PhaseTiming] = field(default_factory=list)
    source: Repo = field(init=False, repr=False)

    @classmethod
    def execute(cls, run: InstallRun, runtime: LaunchRuntime) -> RehearsedUpgrade:
        def harnesses(stack: Stack) -> InstallResult:
            return stack.probe(HarnessesProbe(run.root, run.command.declared_part()))

        return upgrade(
            run.command,
            run.root,
            run.target,
            run.scratch,
            runtime,
            harnesses,
            cls(inherited_phases=[launched.timing() for launched in run.phases]),
        )

    def record_live(self, result: LiveRun) -> LiveRun:
        self.outcome = ObservedInstall(result)
        return result

    def complete(self, result: RehearsedUpgrade) -> RehearsedUpgrade:
        self.outcome = FinishedInstall(result)
        next(self.handlers_for(result))(result)
        return result

    @handles(RehearsedUpgrade)
    def rehearsal_completed(self, result: RehearsedUpgrade) -> None:
        """A rehearsal does not change commands used by running owners."""

    @handles(InstalledUpgrade)
    def installation_completed(self, result: InstalledUpgrade) -> None:
        """Retire competing commands only after publication and live checks succeeded."""
        RuntimePublication.installed().retire_private_commands()

    def starting(self, writer: RootWriter, target: str) -> None:
        self.writer = writer
        self.announcement = writer.starting(("Install starting", f"Target: {target[:12]}"))
        for line in self.announcement.lines():
            print(f"install: {line}", file=sys.stderr)

    @handles(UpgradeRefused)
    def refused(self, error: UpgradeRefused) -> tuple[str, ...]:
        return error.lines()

    @handles(BaseException)
    def crashed(self, error: BaseException) -> tuple[str, ...]:
        # The target tree is already removed here, so paths are compared as imported, never
        # resolved: a removed working directory makes even a non-strict resolve raise.
        package = Path(agent_comms.__file__).parent
        frame = next(
            frame for frame in reversed(extract_tb(error.__traceback__))
            if Path(frame.filename).is_relative_to(package)
        )
        module = ".".join(
            Path(frame.filename).relative_to(package.parent).with_suffix("").parts
        )
        location = self.source.module_file(module)
        return (f"Install failed: {type(error).__name__}: {error}",
                f"{location}:{frame.lineno}")

    @contextmanager
    def running(self, tree: TargetTree, clock: InstallClock) -> Iterator[None]:
        """Every writer runs installed artifacts from outside ``tree``, so the report follows
        the tree's cleanup and a cleanup failure is the install's failure."""
        clock.phases[:0] = self.inherited_phases
        self.source = Repo(checkout=tree.path, github=CorePackage.repository)
        try:
            tree.__enter__()
            try:
                yield
            finally:
                with TreeClosePhase().running(clock):
                    tree.__exit__(*sys.exc_info())
            lines = (*self.outcome.lines(), *self.announcement.lines())
        except BaseException as error:
            self.outcome = FailedInstall(self.outcome, next(self.handlers_for(error))(error))
            try:
                with FailureReportPublicationPhase().running(clock):
                    self.writer.post((*self.outcome.lines(), *self.announcement.lines(),
                                      *self.owners.lines(), *self.bridges.lines()))
            except BaseException as publication_error:
                logging.getLogger(__name__).debug("Report failed: %s", publication_error)
                error.add_note(f"Install failure report also failed: {publication_error}")
                print(f"install: failure report also failed: {publication_error}", file=sys.stderr)
            raise
        else:
            with FinishedReportPublicationPhase().running(clock):
                self.writer.post(lines)
