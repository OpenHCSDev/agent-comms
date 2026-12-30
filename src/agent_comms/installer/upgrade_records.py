"""Pure install/upgrade outcome and rehearsal wire records.

Separated from ``installer.upgrade`` and ``installer.upgrade_phases`` so standing rules
and served tool declarations can decode ``RehearsedUpgrade`` without importing host-only
publication modules (``installer.publication`` -> ``nominal_refactor_advisor``).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated, ClassVar, Self, TextIO

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.bridge_pause import BridgeResume
from agent_comms.cli_verbs.cli_verb import CliCommand
from agent_comms.cli_verbs.read_back import BusReadBack
from agent_comms.cli_verbs.reconcile_stores import StoreDifference
from agent_comms.execution.runtime_processes import RuntimeProcesses
from agent_comms.host_services import RestartedService
from agent_comms.installer.backup import BackupReport, RestoreSpace
from agent_comms.installer.interpreter_operation import PhaseTiming, SubjectPhase
from agent_comms.installer.owner_starts import OwnerStart
from agent_comms.installer.practice import PracticeMeasurement
from agent_comms.installer.probes.carry import (
    Carried,
    Carry,
    CarryOperation,
    RetireInputsOperation,
)
from agent_comms.installer.probes.harnesses import InstallResult
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.installer.reporting import InstallOutcome, UnfinishedInstall
from agent_comms.installer.runtime_retention import RetirementOutcome, SweptRetirement
from agent_comms.installer.runtime_stack import Extendable
from agent_comms.nominal.compact_text import ReportLines
from python_introspect.nominal.field_codec import PathText
from agent_comms.registry.scoped_rule_deal import rule_gate_disabled_reasons


class CarryStepRunner(ABC):
    """Nominal contract for running declared carry operations against a target stack."""

    @abstractmethod
    def call_steps[Answer](
        self, steps: tuple[Carry, ...], operation: CarryOperation[Answer]
    ) -> tuple[Answer, ...]: ...


@dataclass(frozen=True, kw_only=True)
class OwnersPhase(SubjectPhase):
    """One concurrent batch of owner requests, measured by its elapsed wall time."""

    command: type[CliCommand]

    @property
    def subject(self) -> str:
        return self.command.declared_name


@dataclass(frozen=True)
class StepRun:
    """One step's run on one bus, and the schema objects it rebuilt each store for: a rebuild
    of a 1.18 GB bus that said only "1 changed" took a host read to explain. The differences
    live on the step itself, because a report holds its steps as StepRun and the codec
    encodes each by that declared type: a subclass's field never reached the reader."""

    carry: str
    carried: Carried
    differences: tuple[StoreDifference, ...] = ()

    def lines(self) -> tuple[str, ...]:
        return (f"Carried {self.carry}: {self.carried.changed} changed", *(
            f"  {each.path}: {each.difference}" for each in self.differences))


@dataclass(frozen=True)
class RehearsalFiles:
    """The rehearsal's named rewrite set and the restore reservation it requires."""

    identical: int
    rewritten: int
    names: tuple[Annotated[Path, PathText], ...]
    restore_bytes: int

    @classmethod
    def none(cls) -> RehearsalFiles:
        """The files of a rehearsal that rewrote nothing."""
        return cls(0, 0, (), 0)

    @staticmethod
    def declared(steps: tuple[StepRun, ...]) -> frozenset[Path]:
        return frozenset(name for step in steps for name in step.carried.rewritten)

    def require_rehearsal(self, rehearsal: RehearsalFiles) -> None:
        outside = sorted(set(self.names) - set(rehearsal.names))
        if outside:
            raise UpgradeRefused(f"Live carries changed files absent from rehearsal: {outside}")


@dataclass(frozen=True)
class CarriedPass(Extendable):
    """What a rehearsal and a live install share: the steps, the files they changed, and the
    bus read back."""

    steps: tuple[StepRun, ...]
    files: RehearsalFiles
    read: BusReadBack
    retired_inputs: tuple[StepRun, ...] = field(default=(), kw_only=True)

    def after_acceptance(self, pending: tuple[Carry, ...], stack: CarryStepRunner) -> Self:
        return replace(self, retired_inputs=tuple(
            StepRun(step.declared_name, retired) for step, retired in
            zip(pending, stack.call_steps(pending, RetireInputsOperation()), strict=True)
        ))

    def require_read(self, carried_from: BusReadBack) -> None:
        """The bus reads back after its carry what it read before it, or the carry lost
        something on this root."""
        if self.read != carried_from:
            raise UpgradeRefused(
                f"The carried bus read back {self.read}; before its carry it read {carried_from}")


@dataclass(frozen=True)
class RestartedServices:
    services: tuple[RestartedService, ...]

    def service_lines(self) -> tuple[str, ...]:
        return (f"Restarted services: "
                f"{', '.join(service.line() for service in self.services) or 'none'}",)


@dataclass(frozen=True)
class LiveInstall:
    """An install result carrying a live run and its formatted output lines."""

    live: LiveRun

    def live_lines(self) -> tuple[str, ...]:
        return self.live.lines()


@dataclass(frozen=True)
class ObservedInstall(LiveInstall, UnfinishedInstall):
    """A live result returned before harness registration or cleanup can fail."""


@dataclass(frozen=True)
class FinishedInstall(InstallOutcome):
    result: RehearsedUpgrade

    def lines(self, inherited: tuple[PhaseTiming, ...] = ()) -> tuple[str, ...]:
        result = replace(self.result, phases=[*inherited, *self.result.phases])
        return (result.finished, *result.lines())

    def live_lines(self) -> tuple[str, ...]:
        return self.result.live_lines()


class Rehearsal(DeclaredFamily, affix="Rehearsal"):
    """What a run tried before it touched the live bus."""


@dataclass(frozen=True)
class RehearsedFiles(Rehearsal, declared_name=None):
    """A rehearsal that names the files its live pass may rewrite."""

    files: RehearsalFiles
    inputs: tuple[Annotated[Path, PathText], ...]

    def reconcile_arguments(self) -> tuple[str, ...]:
        return ()


@dataclass(frozen=True)
class CarriedRehearsal(CarriedPass, RehearsedFiles):
    copy: PracticeMeasurement
    practice_root: Annotated[Path, PathText]

    def reconcile_arguments(self) -> tuple[str, ...]:
        return ("--practice-root", str(self.practice_root))


@dataclass(frozen=True)
class UncopiedPractice(Rehearsal, declared_name=None):
    copy: PracticeMeasurement = PracticeMeasurement(0)


@dataclass(frozen=True)
class UncopiedRehearsal(RehearsedFiles, UncopiedPractice):
    """A read of the live root found no carry pending and no store to reconcile, so no
    practice copy was taken and the live pass may rewrite nothing. Its own planned
    reconcile, under the hold, still refuses before any write if it names a file."""

    files: RehearsalFiles = field(default_factory=RehearsalFiles.none)
    inputs: tuple[Annotated[Path, PathText], ...] = ()


@dataclass(frozen=True)
class UnchangedRehearsal(UncopiedPractice):
    """Nothing to rehearse: the checkout and lock are already the target's."""


@dataclass(frozen=True)
class FreshRehearsal(Rehearsal):
    """Nothing to rehearse: the target creates the bus."""


@dataclass(frozen=True)
class RetiringRehearsal(FreshRehearsal):
    """The bus at the root moves aside before a fresh one is created there."""


class LiveRun(ReportLines, DeclaredFamily, affix="Run"):
    """What a live install changed."""


@dataclass(frozen=True)
class StoppedOwners(LiveRun, declared_name=None):
    stopped: tuple[str, ...]

    def stopped_lines(self) -> tuple[str, ...]:
        return (f"Stopped owners: {', '.join(self.stopped) or 'none'}",)


@dataclass(frozen=True)
class CarriedRun(CarriedPass, StoppedOwners, RestartedServices):
    started: tuple[OwnerStart, ...]
    restore_space: RestoreSpace
    backup: BackupReport
    retired_backups: tuple[Annotated[Path, PathText], ...]

    def lines(self) -> tuple[str, ...]:
        return (
            *(line for step in self.steps for line in step.lines()),
            *self.stopped_lines(),
            *(line for owner in self.started for line in owner.lines()),
            *self.service_lines(),
            f"Backup: {self.backup.backup} ({self.backup.bytes} bytes)",
            *self.read.lines(),
        )


@dataclass(frozen=True)
class UnchangedRun(LiveRun):
    """Published the installed runtime again and planned the next install."""

    def lines(self) -> tuple[str, ...]:
        return ("Runtime republished; nothing carried",)


@dataclass(frozen=True)
class CreatedRun(RestartedServices, LiveRun, Extendable):
    route: str

    def lines(self) -> tuple[str, ...]:
        return (f"Created bus; route: {self.route}", *self.service_lines())


@dataclass(frozen=True)
class RetiredRun(CreatedRun, StoppedOwners):
    retired: Annotated[Path, PathText]

    def lines(self) -> tuple[str, ...]:
        return (*super().lines(), *self.stopped_lines(), f"Retired bus: {self.retired}")


@dataclass(frozen=True)
class Upgrade(DeclaredFamily, affix="Upgrade"):
    """The source, target and pending carries found by one install."""

    source: str
    target: str
    root: Annotated[Path, PathText]
    pending: tuple[str, ...]

    def lines(self) -> tuple[str, ...]:
        return (f"{self.source[:12]} -> {self.target[:12]}",
                f"Pending carries: {', '.join(self.pending) or 'none'}")


@dataclass(frozen=True)
class RehearsedUpgrade(Upgrade):
    rehearsal: Rehearsal
    phases: list[PhaseTiming] = field(kw_only=True)
    """Every phase shares the one clock until installation and cleanup end."""
    captured_inputs: tuple[PracticeMeasurement, ...] = field(default=(), kw_only=True)
    """Selected copies completed under this install's hold, before its rehearsal."""

    finished: ClassVar[str] = "Install rehearsed"

    def live_lines(self) -> tuple[str, ...]:
        return ()

    def write_phases(self, output: TextIO) -> None:
        """Retain the whole clock in the install's diagnostics, not just its bus summary.

        Called after the run closes, so publication and worker/tree cleanup are included.
        The result JSON retains the same timings as structured records.
        """
        output.write("Phases in run order (own seconds, name, elapsed seconds):\n")
        output.writelines(f"{timed.line()}\n" for timed in self.phases)
        output.flush()

    def lines(self) -> tuple[str, ...]:
        slowest = sorted(self.phases, key=lambda timed: timed.seconds, reverse=True)[:5]
        alarms = tuple(
            f"ALARM: Rule gate is OFF ({reason}) — enable in Settings (rule_gate.mode) "
            "or silence via rule_gate.silence_off_alarm"
            for reason in rule_gate_disabled_reasons(self.root)
        )
        return (*super().lines(),
                *alarms,
                f"Phases: {len(self.phases)} in "
                f"{sum(timed.seconds for timed in self.phases):.1f}s; slowest:",
                *(timed.line() for timed in slowest))


@dataclass(frozen=True)
class InstalledUpgrade(LiveInstall, RehearsedUpgrade, Extendable):
    install: InstallResult
    """The harnesses registered on the bus the target now reads."""
    processes: RuntimeProcesses = field(kw_only=True, default=RuntimeProcesses(()))
    """Applications still running an outgoing runtime; reported, never signalled."""
    retirement: RetirementOutcome = field(
        kw_only=True, default=SweptRetirement((), (), 0))
    """The built runtimes this install took back, from the same scan that reported those
    applications: the builds are per (commit, lock) and immutable, so without this every
    install left one behind for good."""
    bridge_resumes: tuple[BridgeResume, ...] = field(kw_only=True, default=())

    finished: ClassVar[str] = "Install finished"
    """The headline of the post that reports this upgrade."""

    def lines(self) -> tuple[str, ...]:
        return (*super().lines(), *self.live_lines(), *self.processes.lines(),
                self.retirement.line(),
                *(line for outcome in self.bridge_resumes for line in outcome.lines()))


@dataclass(frozen=True)
class UnresumedUpgrade(InstalledUpgrade):
    """Installed, with session bridges paused for the swap that did not come back: the
    install exits non-zero after reporting it."""

    finished: ClassVar[str] = "Install finished; session bridges not resumed"
