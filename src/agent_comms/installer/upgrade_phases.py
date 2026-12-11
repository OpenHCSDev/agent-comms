from __future__ import annotations

import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Annotated, Self

from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.cli_verbs.cli_verb import CliCommand
from agent_comms.cli_verbs.planned_reconcile import PlannedReconcileCliCommand
from agent_comms.cli_verbs.read_back import BusReadBack, ReadBackCliCommand
from agent_comms.cli_verbs.reconcile_stores import ReconcileStoresCliCommand, StoreDifference
from agent_comms.cli_verbs.start import StartCliCommand
from agent_comms.cli_verbs.stop import StopCliCommand
from agent_comms.cli_verbs.target_action import TargetActionCliCommand
from agent_comms.execution.root_host_store import RootHostStore
from agent_comms.execution.root_runtime import RootRuntime, RootRuntimeStore
from agent_comms.host_services import HostService, RestartedService
from agent_comms.installer.carry import CarryChain
from agent_comms.installer.installer_choice import InstallerChoice
from agent_comms.installer.interpreter_operation import (
    CopyPhase,
    InstallClock,
    ReadBackVerifyPhase,
    RuntimePublicationPhase,
    StartServicesPhase,
    StopServicesPhase,
    SubjectPhase,
)
from agent_comms.installer.owner_starts import OwnerStart
from agent_comms.installer.practice import PracticeCopy
from agent_comms.installer.probes.carry import (
    Carried,
    Carry,
    CarryOperation,
    CarryProbe,
    FirstPendingOperation,
    RetireInputsOperation,
)
from agent_comms.installer.probes.commands import (
    CliCommandProbe,
    CliOutput,
    CliRefusedError,
    CliUndecodableError,
)
from agent_comms.installer.probes.owners import OwnerActionsProbe, RunningOwnersProbe
from agent_comms.installer.probes.publication import PublicationProbe
from agent_comms.installer.probes.report import InstallReportProbe
from agent_comms.installer.probes.services import ServingProbe
from agent_comms.installer.refusals import OwnersNotRestarted, RuntimeWireChanged, UpgradeRefused
from agent_comms.installer.reporting import RootWriter
from agent_comms.installer.runtime_stack import Extendable, RuntimeStack, TargetRuntime
from agent_comms.installer.runtime_wire import CrossesRuntimes
from agent_comms.nominal.field_codec import PathText
from agent_comms.projects.storage_rules import StorageRule
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.storage.locked_store import FilesRequest, LiveFilesRequest
from agent_comms.storage.maintenance_barrier import (
    MaintenanceBarrier,
    MaintenanceOperator,
    MaintenanceState,
)
from agent_comms.storage.typed_table import ExternalStore


@dataclass(frozen=True)
class RuntimeWriter(RootWriter):
    root: Path
    stack: Stack

    def post(self, lines: tuple[str, ...]) -> None:
        self.stack.probe(InstallReportProbe(self.root, "\n".join(lines)))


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

    def after_acceptance(self, pending: tuple[Carry, ...], stack: TargetStack) -> Self:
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
class ServicesStopped:
    """Stopped services return to their original stack until a start succeeds."""

    services: tuple[HostService, ...]
    give_back: ExitStack

    def start_on(self, stack: TargetStack) -> RestartedServices:
        restarted = stack.start_services(self.services)
        self.give_back.pop_all()
        return RestartedServices(restarted)


@dataclass
class OwnersStopped:
    """The agent owners a live install stopped, from its start message on. Until a
    published runtime takes them over, every exit starts the same owners again on the
    installed runtime, and their start outcomes join the install's report."""

    stopped: list[str] = field(default_factory=list)
    started: tuple[OwnerStart, ...] = ()
    give_back: ExitStack = field(default_factory=ExitStack)
    hold: ExitStack = field(default_factory=ExitStack)
    """The maintenance hold an install took with these owners, when it took one. It lasts to
    its release, before anything starts on the root again, or to the install's exit."""

    def stop(self, stack: Stack, root: Path) -> None:
        """Each owner is remembered once, before its batch, so a partly refused stop still
        starts again every owner it stopped, and one restarted since is not started twice."""
        running = stack.running_owners(root)
        self.stopped.extend(name for name in running if name not in self.stopped)
        for outcome in stack.owners(root, StopCliCommand, running):
            outcome.require_success(UpgradeRefused)
        # Restart candidates do not describe the physical host's lifetime.
        RootHostStore.at(root).retire_host().require_retired(root)

    @contextmanager
    def given_back_on(self, stack: Stack, root: Path) -> Iterator[None]:
        """Every exit starts the stopped owners on ``stack`` again, unless a published
        runtime took them over (``give_back.pop_all``). When the install itself is failing,
        a refused restart carries that failure instead of replacing it."""
        self.give_back.callback(self.start_on, stack, root)
        try:
            yield
        except BaseException as failure:
            try:
                self.give_back.close()
            except UpgradeRefused as restart:
                raise OwnersNotRestarted(failure, restart) from failure
            raise
        self.give_back.close()

    def start_on(self, stack: Stack, root: Path) -> tuple[OwnerStart, ...]:
        self.started = stack.owners(root, StartCliCommand, self.stopped)
        for outcome in self.started:
            outcome.require_success(UpgradeRefused)
        return self.started

    def published_on(self, stack: Stack, root: Path) -> tuple[OwnerStart, ...]:
        """The installed runtime is no longer published, so it never takes these owners
        back, even when a start on ``stack`` fails."""
        self.give_back.pop_all()
        return self.start_on(stack, root)

    def retired(self) -> None:
        """The owners belong to a bus moved aside; nothing starts them again."""
        self.give_back.pop_all()

    def held_for_restore(self, maintenance: MaintenanceBarrier) -> MaintenanceState:
        """The hold a restore works under, ended by the release that follows the restore.
        An install releases its hold before it restarts its services, so a service that does
        not serve again finds the root open and the restore takes a new hold here. Install
        9bede72a3 took it with nothing to end it: its own restart of the owners was refused
        and the fleet stayed down until the installer exited."""
        operator = MaintenanceOperator.current()
        held = maintenance.held_by(operator)
        self.hold.callback(maintenance.released_by, operator)
        return held

    def release(self) -> None:
        """Ends the hold; a later call finds nothing left to end."""
        self.hold.close()

    def keep(self) -> None:
        """Nothing starts on the root again, and its hold stays draining."""
        self.hold.pop_all()
        self.give_back.pop_all()

    @contextmanager
    def held_on_failure(self) -> Iterator[None]:
        """A raise inside leaves a root its runtime may not open: no owner starts on it."""
        try:
            yield
        except BaseException:
            self.keep()
            raise

    def lines(self) -> tuple[str, ...]:
        return tuple(line for owner in self.started for line in owner.lines())


@dataclass(frozen=True)
class Stack(RuntimeStack):
    """A built installation the install operates through: its bus CLI, services and owners."""

    def for_root(self, root: Path) -> Self:
        """Use the retained root's runtime; an unpublished root has no outgoing runtime."""
        try:
            recorded = RootRuntimeStore.at(root).read()
        except FileNotFoundError:
            return self
        return replace(self, runtime=recorded.runtime())

    def require_runtime_wire(self) -> None:
        """Compare the target's wire with the source stamped into this installed wheel.

        Isolated Python ignores the target installer's PYTHONPATH: the old wheel, not
        the current checkout or its build metadata, owns the outgoing Core identity.
        """
        commit = self.commands.run(
            self.python, "-I", "-c",
            "from agent_comms.package_stamp import STAMP; print(STAMP.commit())",
        ).strip()
        paths = tuple(dict.fromkeys(member.path for member in CrossesRuntimes.declarations()))
        present = self.commands.git(self.checkout, "ls-tree", "--name-only", "-r", commit,
                                    "--", *paths).splitlines()
        sources = {path: self.commands.git(self.checkout, "show", f"{commit}:{path}")
                   for path in present}
        drift = CrossesRuntimes.drift_sources(sources)
        if drift:
            raise RuntimeWireChanged(commit, drift)


    def publish(self, root: Path) -> None:
        """The selected interpreter owns console metadata and harness declarations, and
        ``root`` belongs to this stack's runtime from now on."""
        with RuntimePublicationPhase().running(self.commands.clock):
            self.probe(PublicationProbe())
            RootRuntime.publish(root, self.runtime)


    def cli[Answer: CliResult](self, root: Path, command: type[CliCommand[Answer]],
                               *arguments: str) -> Answer:
        """This bus's answer to ``command``, never the route's, decoded as the result the
        command declares."""
        invocation = command.invocation(*arguments)
        return self.cli_reply(CliCommandProbe(("--root", str(root), *invocation)),
                              partial(CliOutput.answer, result=command.result_type()))

    def cli_reply[Answer](self, probe: CliCommandProbe,
                          decode: Callable[[CliOutput], Answer]) -> Answer:
        """One failure/retry policy; CliOutput owns decoding and exit-code validation."""
        verb = f"agent-comms {' '.join(probe.arguments)}"
        for _ in range(240):
            try:
                return decode(self.probe(probe))
            except CliUndecodableError as undecodable:
                raise UpgradeRefused(f"{verb}: undecodable answer: {undecodable}") from undecodable
            except CliRefusedError as refused:
                if not refused.failure.is_retryable():
                    raise UpgradeRefused(f"{verb}: {refused}") from refused
                waited = refused
            time.sleep(5)
        raise UpgradeRefused(f"{verb}: still unavailable after 20 minutes: {waited}")

    def restore_stores(self, hold: MaintenanceState) -> MaintenanceState:
        """Retarget the caller's hold while the outgoing runtime rebuilds projections."""
        root = Path(hold.root)
        recorded = RootRuntimeStore.at(root).read()
        runtime = recorded.runtime()
        outgoing = replace(self, runtime=runtime)
        maintenance = MaintenanceBarrier(RegistryStore.at(root).path)
        hold = maintenance.retarget(hold, runtime)
        with hold.holding():
            outgoing.cli(root, ReconcileStoresCliCommand)
        return hold

    def running_owners(self, root: Path) -> list[str]:
        """Use the restart request's receiving declaration in the selected runtime."""
        return self.probe(RunningOwnersProbe(root))

    def owners(self, root: Path, command: type[CliCommand],
               names: list[str]) -> tuple[OwnerStart, ...]:
        """Run and decode the owner selection in the runtime that owns its CLI."""
        if not names:
            return ()
        with OwnersPhase(command=command).running(self.commands.clock):
            invocation = TargetActionCliCommand.invocation(
                "--project", str(self.checkout),
                "--operation", command.declared_name, "--targets", *names)
            return self.cli_reply(OwnerActionsProbe(("--root", str(root), *invocation)),
                                  partial(CliOutput.decoded, result=tuple[OwnerStart, ...]))

    @contextmanager
    def services_stopped(self, restore_on: Stack) -> Iterator[ServicesStopped]:
        """The restart is registered before the stop, so a stop interrupted after systemd
        acted (a SIGTERM to an installer inside the stopped unit) still starts them again."""
        stopped = HostService.instances()
        with ExitStack() as give_back:
            give_back.callback(restore_on.start_services, stopped)
            with StopServicesPhase().running(self.commands.clock):
                HostService.stop_all(stopped)
            yield ServicesStopped(stopped, give_back)

    def start_services(self, stopped: tuple[HostService, ...]) -> tuple[RestartedService, ...]:
        with StartServicesPhase().running(self.commands.clock):
            for service in stopped:
                service.start()
            instances = tuple(dict.fromkeys((*stopped, *HostService.start_enabled())))
            services = tuple(service.running_on(self.python) for service in instances)
            self.probe(ServingProbe())
            return services

    def require_opens(self, root: Path) -> None:
        """A restored root opens under this runtime's declarations, the check every opening
        makes (TableSchema.require_schema), answered by this runtime's own CLI: install 13
        released a half-restored ledger that every later opening refused (install 14,
        2026-10-24)."""
        differing = self.cli(root, PlannedReconcileCliCommand).rewritten
        if differing:
            raise UpgradeRefused(
                f"Rollback left stores that differ from {self.runtime.prefix.name}'s "
                f"declarations: {', '.join(map(str, differing))}; maintenance stays held")

    def verify(self, root: Path) -> BusReadBack:
        """What the carried bus answers through the CLI of the runtime that serves it next."""
        with ReadBackVerifyPhase().running(self.commands.clock):
            return self.cli(root, ReadBackCliCommand)


@dataclass(frozen=True)
class TargetStack(TargetRuntime, Stack):
    """The built target owns carry declarations and the locks its worker borrows."""

    @contextmanager
    def borrowing(self, stores: tuple[type[ExternalStore], ...],
                  files: FilesRequest) -> Iterator[TargetStack]:
        """The installer retains file locks through rollback; workers only borrow them."""
        if not stores:
            yield self
            return
        with ExitStack() as lifetime:
            locks = tuple(lock for store in stores for lock in store.borrowed_locks(lifetime, files))
            program = self.program.borrowing(locks)
            lifetime.callback(self.commands.close_program, self.python, program)
            yield replace(self, program=program)

    def call_steps[Answer](self, steps: tuple[Carry, ...],
                           operation: CarryOperation[Answer]) -> tuple[Answer, ...]:
        """Run the target's declared passes in order, in its own worker."""
        if not steps:
            return ()
        return self.probe(CarryProbe(operation, steps, self.program.inherited_locks))


@dataclass(frozen=True)
class PracticeBus:
    """Pending selection dry-runs every step on the live root before maintenance holds
    it, so nothing is copied to choose: a dry run reads the live stores under their own
    locks and writes no store data, because every carry writes only when applying.
    Taking a store's lock creates its lock file, and that file's directory, when it
    does not exist yet; live writers wait while a dry run holds a lock. Reading a WAL
    database updates its shared-memory index (``-shm``), as every SQLite reader does,
    and creates the index when it is missing. Apply runs use the selected practice
    inputs, then the backed-up live root under maintenance."""

    scratch: Path
    copy: PracticeCopy
    original_root: Path
    spill_dir: Path
    clock: InstallClock

    @classmethod
    @contextmanager
    def of(cls, root: Path, installer: InstallerChoice, spill_dir: Path, clock: InstallClock
           ) -> Iterator[PracticeBus]:
        parent = installer.scratch(StorageRule.load(root))
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        spill_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (
            tempfile.TemporaryDirectory(dir=parent, prefix="practice-") as scratch,
            tempfile.TemporaryDirectory(dir=spill_dir, prefix="practice-carry-") as spill,
        ):
            yield cls(Path(scratch), PracticeCopy(root, Path(scratch) / "bus"), root,
                      Path(spill), clock)

    def pending(self, chain: CarryChain, staged: TargetStack) -> tuple[type[Carry], ...]:
        """Read-only dry runs in one worker stop at the first step that says work remains."""
        unfinished = chain.unfinished_at(self.original_root).steps
        if not unfinished:
            return ()
        steps = tuple(step(LiveFilesRequest(self.original_root), self.spill_dir)
                      for step in unfinished)
        (position,) = staged.call_steps(steps, FirstPendingOperation())
        return unfinished[position:]

    def select(self, pending: tuple[Carry, ...], reconciled: tuple[Path, ...]) -> tuple[Path, ...]:
        # This is the one input union consumed by both rehearsal and live backup.
        paths = tuple(sorted({
            *RegistryStore.at(self.original_root).stored_files(),
            RootRuntimeStore.path_in(self.original_root),
            *(self.original_root / path for path in reconciled),
            *(path for step in pending for path in step.input_files()),
        }))
        with CopyPhase().running(self.clock):
            self.copy.include(paths)
            self.copy.retain(paths)
        return self.copy.copied_names


class StopsOwners:
    """A bus whose agent owners run: they stop the moment the install announces its start,
    not after the rehearsal, and start again on the installed runtime on any exit that
    no published runtime took them over from."""

    @classmethod
    @contextmanager
    def owners_stopped(cls, root: Path, installed: Stack,
                       staged: TargetStack) -> Iterator[OwnersStopped]:
        owners = OwnersStopped()
        with owners.given_back_on(installed, root):
            owners.stop(installed, root)
            yield owners
