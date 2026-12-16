"""Upgrade a retained bus and the checkout that runs it: what ``agent-comms install`` runs.

``agent-comms install`` checks out the target revision and runs this package from that
revision's ``src`` (``python -m agent_comms.installer``), so its steps are the
target's. The target's stack is built into its own runtime, relocked to the latest
OpenHCSDev mains, and must import Toad and the ACP client. Each carry step's dry run
on the bus says whether it is pending; each runs with the target's
``src`` and ``tools`` (``agent_comms.installer.carry``). Every run first rehearses on a
copy of the bus: the steps, then ``who``, ``threads`` and ``history`` reads, and
every file no step names as rewritten must be unchanged by saved-file size,
nanosecond mtime and inode, and the installed runtime answers the owner probe the live
run asks before its stop. ``--rehearse`` stops there.

A live run then stops the running agent owners with the installed CLI, backs up only
files the rehearsal changed, moves the checkout, prepares native Pi, carries the bus,
reads it back, publishes the built runtime and starts only the owners it stopped. A
failure after the backup restores the original runtime and data. No saved input is
replayed: owners start by the normal start path. The installer reports its
start and result through the bus's ordinary publisher.
"""
from __future__ import annotations

import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, ClassVar, TextIO

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.cli_bridges.bridge_pause import (
    BridgeResume,
    SessionBridge,
    SessionBridgeResumes,
)
from agent_comms.cli_verbs.planned_reconcile import PlannedReconcileCliCommand
from agent_comms.cli_verbs.read_back import BusReadBack
from agent_comms.cli_verbs.reconcile_stores import ReconcileStoresCliCommand
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.root_runtime import RootRuntimeStore
from agent_comms.execution.runtime_processes import RuntimeProcesses
from agent_comms.host_services import HostService
from agent_comms.installer.active_route import (
    ActiveRoute,
    RouteFile,
    RouteFileSelection,
    active_route_path,
)
from agent_comms.installer.installer_choice import InstallerChoice
from agent_comms.installer.upgrade_phases import (
    OwnersStopped,
    PracticeBus,
    RuntimeWriter,
    Stack,
    TargetStack,
)
from agent_comms.installer.upgrade_records import (
    CarriedPass,
    CarriedRehearsal,
    CarriedRun,
    CreatedRun,
    FinishedInstall,
    FreshRehearsal,
    InstalledUpgrade,
    LiveInstall,
    LiveRun,
    ObservedInstall,
    Rehearsal,
    RehearsedFiles,
    RehearsalFiles,
    RehearsedUpgrade,
    RestartedServices,
    RetiredRun,
    RetiringRehearsal,
    StepRun,
    StoppedOwners,
    UnchangedRehearsal,
    UnchangedRun,
    UncopiedPractice,
    UncopiedRehearsal,
    UnresumedUpgrade,
    Upgrade,
)
from agent_comms.nominal.compact_text import ReportLines
from agent_comms.installer.backup import (
    BackupReport,
    RestoreSpace,
    SavedFile,
    StoreBackup,
    bus_files,
    bus_resources,
    pinned_bus_files,
    saved_bus_files,
)
from agent_comms.installer.carry import CarryChain
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.registry.scoped_rule_deal import rule_gate_disabled_reasons
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.interpreter_operation import (
    AbortMaintenancePhase,
    AfterMigrationFileScanPhase,
    BackupRetirePhase,
    BeforeMigrationFileScanPhase,
    BeginMaintenancePhase,
    ClearMaintenancePhase,
    ConfirmBridgePhase,
    DiscoverAndPauseBridgePhase,
    GitPhase,
    InstallRunPhase,
    LiveCheckoutPreparePhase,
    LivePhase,
    OutgoingRuntimeMaintenancePhase,
    PhaseTiming,
    PracticePhase,
    PreparePhase,
    ProcessScanPhase,
    ReleaseBridgePhase,
    RestoredCheckoutPreparePhase,
    RestoreSpaceBackupPhase,
    RetargetMaintenancePhase,
    RouteAndRuntimePublicationPhase,
    RuntimeRetirementPhase,
    StartingReportPublicationPhase,
    StoresAndRouteBackupPhase,
    TargetProgram,
)
from agent_comms.installer.owner_starts import OwnerStart
from agent_comms.installer.practice import PracticeMeasurement
from agent_comms.installer.probes.carry import (
    Carried,
    Carry,
    MigrateOperation,
    WriterOwnedOpeningProbe,
)
from agent_comms.installer.probes.harnesses import InstallResult
from agent_comms.installer.probes.publication import SelectedRouteProbe
from agent_comms.installer.refusals import (
    InstallRolledBack,
    UpgradeRefused,
)
from agent_comms.installer.reporting import (
    InstallOutcome,
    RootWriter,
    UnfinishedInstall,
    UnpostedWriter,
)
from agent_comms.installer.request import InstallRequest
from agent_comms.installer.runtime_home import RehearsalHome
from agent_comms.installer.runtime_resolution import RuntimeResolution
from agent_comms.installer.runtime_retention import (
    RetirementOutcome,
    RuntimeRetention,
    SweptRetirement,
)
from agent_comms.installer.runtime_stack import Extendable
from agent_comms.installer.target_tree import TargetTree
from agent_comms.messaging.bus import Bus
from agent_comms.messaging.recorded_bus import RecordedBusIdentity
from agent_comms.nominal.field_codec import PathText
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.repo import Repo
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.storage.locked_store import (
    BusFile,
    DeclaredFile,
    FilesRequest,
    InstallationFiles,
    LiveFilesRequest,
    UndeclaredFile,
)
from agent_comms.storage.maintenance_barrier import (
    MaintenanceBarrier,
    MaintenanceOperator,
    MaintenanceState,
)
from agent_comms.storage.typed_table import ExternalStore

if TYPE_CHECKING:
    from agent_comms.installer.install_report import InstallReport


def carried(
    files: FilesRequest,
    before: dict[DeclaredFile | UndeclaredFile, dict[Path, SavedFile]],
    steps: tuple[StepRun, ...], expected: frozenset[Path],
    external: tuple[type[ExternalStore], ...] = (),
) -> RehearsalFiles:
    """Only the files a step names as rewritten may differ from ``before``."""
    after = bus_files(files, external)
    physical = {key for key in before.keys() | after.keys()
                if before.get(key) != after.get(key)}
    members = {member: resource.path for resource, snapshot in (*before.items(), *after.items())
               for member in snapshot}
    changed = {resource.path for resource in physical}
    declared = {members.get(path, path) for path in RehearsalFiles.declared(steps)}
    unnamed = sorted(changed - declared)
    if unnamed:
        raise UpgradeRefused(f"Carries changed files no step names: {unnamed}")
    outside = sorted(changed - {members.get(path, path) for path in expected})
    if outside:
        raise UpgradeRefused(f"Carries changed files outside the expected set: {outside}")
    return RehearsalFiles(
        identical=len({resource.path for resource in before} - changed), rewritten=len(changed),
        names=tuple(sorted(changed)),
        restore_bytes=sum(file.size for key in physical & before.keys()
                          for file in before[key].values()))


def upgrade(command: InstallRequest, root: Path, target: str, scratch: Path,
            runtime: LaunchRuntime,
            harnesses: Callable[[Stack], InstallResult], report: InstallReport) -> RehearsedUpgrade:
    """``scratch`` holds the target's worktree the launcher runs this source from; this
    run owns it and removes it. A live run ends by registering the ``harnesses``."""
    commands = InstallCommands()
    tree = TargetTree(scratch, target, repo=command.checkout)
    bridges = report.bridges
    with (
        InstallRunPhase().running(commands.clock),
        ExitStack() as practice_lifetime,
        commands,
        report.running(tree, commands.clock),
    ):
        with PreparePhase().running(commands.clock):
            StoreBackup.complete_interrupted(
                root, command.spill_dir,
                # restore_stores runs in the root's recorded runtime, never this stack's.
                Stack(command.checkout, commands, runtime=runtime).restore_stores)
            current = commands.git(command.checkout, "rev-parse", "HEAD").strip()
            with commands.timing(GitPhase(
                command.checkout, ("merge-base", "--is-ancestor", current, target),
            )):
                follows = Repo.descends(command.checkout, current, target)
            if not follows:
                raise UpgradeRefused(f"{target[:12]} does not follow the checkout's {current[:12]}")
            if commands.git(command.checkout, "status", "--porcelain",
                            "--untracked-files=no").strip():
                raise UpgradeRefused("The checkout has local changes")
            try:
                chain = CarryChain.at(tree.path)
            except ValueError as error:
                raise UpgradeRefused(str(error)) from None
            member = Install.member(root, command.retire)
            installed = Stack(tree.path, commands).for_root(root)
            if not installed.python.exists():
                raise UpgradeRefused(f"No installed stack at {installed.python}")
            installed.require_runtime_wire()
            installed.require_uv()
        staged = TargetStack(tree.path, commands, runtime=runtime,
                             program=TargetProgram(tree.steps_package))
        if not runtime.runs_this_process:
            raise UpgradeRefused("The prepared install must run in its built target runtime")
        staged.complete()
        with StartingReportPublicationPhase().running(commands.clock):
            report.starting(command.mode.destination(member.initial_writer(root, installed)), target)
        with command.mode.owners_stopped(member, root, installed, staged, bridges) as report.owners:
            captured = tuple(staged.probe(probe) for probe in command.selected_inputs)
            with PracticePhase().running(commands.clock):
                install, rehearsal = member.rehearsed(
                    command.checkout, root, current, target, chain, installed, staged, tree,
                    command.installer, command.spill_dir, lifetime=practice_lifetime)
            result = report.complete(replace(
                command.mode.finish(install, rehearsal, bridges, harnesses, report),
                captured_inputs=captured))
    bridges.require_resumed()
    return result


@dataclass(frozen=True)
class Install[Rehearsed: Rehearsal](ABC):
    """One run once the target's stack is relocked: what it changes on the bus. Its live
    pass takes the rehearsal its own kind produced."""

    checkout: Path
    root: Path
    current: str
    target: str
    chain: CarryChain
    pending: tuple[Carry, ...]
    installed: Stack
    staged: TargetStack
    tree: TargetTree
    installer: InstallerChoice
    spill_dir: Path

    @classmethod
    def initial_writer(cls, root: Path, installed: Stack) -> RootWriter:
        """The outgoing runtime posts until the target's runtime takes the bus over, unless
        the route file refuses it as a borrower; install's own route step replaces that file."""
        return RouteFile.read(active_route_path()).outgoing_writer(cls, root, installed)

    @staticmethod
    def borrowed_writer(root: Path, installed: Stack) -> RootWriter:
        return RuntimeWriter(root, installed)

    @staticmethod
    def unposted_writer() -> RootWriter:
        return UnpostedWriter()

    def backed_up(self, files: tuple[Path, ...]) -> tuple[StoreBackup, RouteFileSelection]:
        with StoresAndRouteBackupPhase().running(self.staged.commands.clock):
            backup = StoreBackup.take(self.root, active_route_path(), files, self.spill_dir)
            backup.require_route_revision()
            selected = self.staged.probe(SelectedRouteProbe())
            backup.require_route_revision()
            return backup, selected

    def checkout_target(self) -> None:
        """The live checkout moves to the target before anything runs from it."""
        with LiveCheckoutPreparePhase().running(self.staged.commands.clock):
            self.staged.commands.git(self.checkout, "merge", "--ff-only", "-q", self.target)
            Checkout(self.checkout).update_submodules()
            self.staged.sync_test_environment(Checkout(self.checkout))

    def publish(self, backup: StoreBackup, selected: RouteFileSelection) -> str:
        """The converted bus's route is ready before new runtime entrypoints open it."""
        with RouteAndRuntimePublicationPhase().running(self.staged.commands.clock):
            incoming = ActiveRoute(self.root.absolute(), RecordedBusIdentity.capture(Bus.path_in(self.root)))
            route = backup.rebind_route(incoming, selected)
            self.staged.publish(self.root)
            return route

    @staticmethod
    def member(root: Path, retire: bool) -> type[Install]:
        """What exists at ``root`` decides how much of an install it needs."""
        if retire:
            return RetiringInstall
        if BusFile.fresh(root):
            return FreshInstall
        return ExistingBusInstall

    @classmethod
    @contextmanager
    def bridges_paused(cls, installed: Stack, staged: TargetStack,
                       bridges: SessionBridgeResumes) -> Iterator[None]:
        """Session bridges close their bus resources before the install holds the bus. A
        bridge paused under the hold dies on its exit-time registry write and never answers
        (installs 21 and 22, 2026-10-25: MaintenanceHeldError, then an empty pause reply)."""
        with ExitStack() as paused:
            with DiscoverAndPauseBridgePhase().running(staged.commands.clock):
                paused.enter_context(bridges.holding(SessionBridge.running(installed.home)))
            yield

    @classmethod
    @contextmanager
    def owners_kept(cls, root: Path, installed: Stack,
                    staged: TargetStack) -> Iterator[OwnersStopped]:
        """Every owner keeps running: none runs at the root, or the run touches only a copy."""
        yield OwnersStopped()

    @classmethod
    def owners_stopped(cls, root: Path, installed: Stack,
                       staged: TargetStack) -> AbstractContextManager[OwnersStopped]:
        return cls.owners_kept(root, installed, staged)

    @classmethod
    @abstractmethod
    def rehearsed(cls, checkout: Path, root: Path, current: str, target: str,
                  chain: CarryChain, installed: Stack, staged: TargetStack, tree: TargetTree,
                  installer: InstallerChoice, spill_dir: Path,
                  *, lifetime: ExitStack) -> tuple[Install, Rehearsal]:
        """This member's install, with what is pending, and its rehearsal."""

    def reported(self, rehearsal: Rehearsed) -> RehearsedUpgrade:
        return RehearsedUpgrade(
            self.current, self.target, self.root,
            tuple(step.declared_name for step in self.pending), rehearsal,
            phases=self.staged.commands.clock.phases)

    def finished(self, rehearsal: Rehearsed, bridges: SessionBridgeResumes,
                 harnesses: Callable[[Stack], InstallResult], report: InstallReport) -> InstalledUpgrade:
        with LivePhase().running(self.staged.commands.clock):
            rehearsed = self.reported(rehearsal)
            try:
                live_run = self.install(rehearsal, bridges, report)
                self.chain.finish_at(self.root)
                if self.installed.python != self.staged.python:
                    self.staged.commands.close_runtime(self.installed.python)
                installed_harnesses = harnesses(self.staged)
                with ProcessScanPhase().running(self.staged.commands.clock):
                    processes = RuntimeProcesses.observe(self.staged.runtime)
                # The same reading decides both questions: who is still on an old
                # runtime, and which built runtimes nobody is on at all.
                with RuntimeRetirementPhase().running(self.staged.commands.clock):
                    retirement = RuntimeRetention.after_install(
                        self.staged.runtime, self.installed.runtime, processes, self.root,
                        self.spill_dir,
                    ).retire()
            finally:
                # Includes rollback, a failed pause, and failures after the live run.
                with ConfirmBridgePhase().running(self.staged.commands.clock):
                    bridges.confirm()
            finished = InstalledUpgrade(
                rehearsed.source, rehearsed.target, rehearsed.root, rehearsed.pending,
                rehearsed.rehearsal, live_run, installed_harnesses,
                phases=self.staged.commands.clock.phases, processes=processes,
                retirement=retirement, bridge_resumes=tuple(bridges.outcomes))
            return (finished.extended(UnresumedUpgrade)
                    if bridges.failures else finished)

    def install(self, rehearsal: Rehearsed, bridges: SessionBridgeResumes,
                report: InstallReport) -> LiveRun:
        """Bridges paused before the hold (bridges_paused) exec in place once live() publishes
        or rolls back; the installed pointer, not a copied target version, selects each
        successor. Each serve retains its recorded owner's PID and start time. A successor
        serves only once the bus opens, so the hold clears before any bridge resumes; a
        failure that kept the hold draining (held_on_failure) left nothing to clear."""
        try:
            return report.record_live(self.live(rehearsal, report))
        finally:
            report.owners.release()
            with ReleaseBridgePhase().running(self.staged.commands.clock):
                bridges.release()

    @abstractmethod
    def live(self, rehearsal: Rehearsed, report: InstallReport) -> LiveRun: ...


class ExistingBusInstall[Rehearsed: Rehearsal](Install[Rehearsed]):
    """A bus is already at the root. When a carry step exists or a store's schema differs
    from the target's, one practice copy of it answers what is pending and carries the
    rehearsal; otherwise nothing could change, and no copy is taken."""

    @classmethod
    @contextmanager
    def owners_stopped(cls, root: Path, installed: Stack,
                       staged: TargetStack) -> Iterator[OwnersStopped]:
        """One hold, one stop and one retarget per install, all at its start. The outgoing
        runtime stops the owners: their stores still hold its declarations until this
        install carries them, and the target refuses every store whose shape it has not
        carried yet (install of 7dbd43736, 2026-10-25: #3193 rekeyed CurrentNativeCursor,
        so the target's stop refused the coordinator file before any carry ran). Only then
        does the hold move to the target, and from there to its release it refuses every
        other writer and every owner start, so nothing writes the root before the backup."""
        clock = staged.commands.clock
        with OutgoingRuntimeMaintenancePhase().running(clock):
            RootRuntimeStore.at(root).adopt(installed.runtime)
        maintenance = MaintenanceBarrier(RegistryStore.at(root).path)
        owners = OwnersStopped()
        with owners.given_back_on(installed, root):
            with owners.hold:
                with BeginMaintenancePhase().running(clock):
                    held = maintenance.begin(MaintenanceOperator.current())
                owners.hold.callback(maintenance.released_by, MaintenanceOperator.current())
                with held.holding():
                    owners.stop(installed, root)
                with RetargetMaintenancePhase().running(clock):
                    held = maintenance.retarget(held, staged.runtime)
                owners.hold.enter_context(held.holding())
                yield owners

    @classmethod
    def rehearsed(cls, checkout: Path, root: Path, current: str, target: str,
                  chain: CarryChain, installed: Stack, staged: TargetStack, tree: TargetTree,
                  installer: InstallerChoice, spill_dir: Path,
                  *, lifetime: ExitStack) -> tuple[Install, Rehearsal]:
        CarryChain.require_crossed(checkout, root, target)
        practice = lifetime.enter_context(
            PracticeBus.of(root, installer, spill_dir, staged.commands.clock))
        pending = practice.pending(chain, staged)
        reconciled = staged.cli(
            root, PlannedReconcileCliCommand, "--carrying",
            *(store.declared_name for store in Carry.writer_declarations(pending)),
        ).rewritten
        install = cls.of(checkout, root, current, target, chain, pending, reconciled,
                         installed, staged, tree, installer, spill_dir)
        if pending or reconciled:
            return install, install.rehearsal(practice, reconciled)
        return install, install.uncopied()

    @classmethod
    def of(cls, checkout: Path, root: Path, current: str, target: str, chain: CarryChain,
           pending: tuple[type[Carry], ...], reconciled: tuple[Path, ...],
           installed: Stack, staged: TargetStack, tree: TargetTree,
           installer: InstallerChoice, spill_dir: Path) -> ExistingBusInstall:
        """A bus already carried, on the target, built from the installed lock needs nothing."""
        unchanged = not pending and not reconciled and current == target and RuntimeResolution.installed().matches(
            staged.lock, staged, target)
        member = (ChangedInstall, UnchangedInstall)[unchanged]
        steps = tuple(step(LiveFilesRequest(root), spill_dir) for step in pending)
        return member(checkout, root, current, target, chain, steps, installed, staged,
                      tree, installer, spill_dir)

    @abstractmethod
    def rehearsal(self, practice: PracticeBus, reconciled: tuple[Path, ...]) -> Rehearsed: ...

    @abstractmethod
    def uncopied(self) -> Rehearsed:
        """This member's rehearsal when nothing on the bus could change."""


@dataclass(frozen=True)
class PreparedMigration(Extendable):
    """The held bus as the outgoing runtime read it, before any migration."""

    hold: MaintenanceState
    before: dict[DeclaredFile | UndeclaredFile, dict[Path, SavedFile]]
    read: BusReadBack
    files: FilesRequest
    pins: ExitStack
    writer_stores: tuple[type[ExternalStore], ...] = ()

    @property
    def root(self) -> Path:
        return self.files.root

    @classmethod
    def capture(cls, hold: MaintenanceState, outgoing: Stack, files: FilesRequest,
                steps: tuple[Carry, ...] = ()) -> PreparedMigration:
        """Snapshot the held bus and the chain's declared external locations, pinned until
        ``carry`` compares them, so only a step's own write can move their bytes."""
        writer_stores = Carry.writer_declarations(steps)
        with BeforeMigrationFileScanPhase().running(outgoing.commands.clock):
            resources = bus_resources(files, writer_stores)
            with pinned_bus_files(files, resources) as pins:
                before = saved_bus_files(files, resources)
                # The outgoing runtime reads the root it owns: a practice copy is already the
                # target's (its copy retired processes), so its baseline is read at its source.
                return cls(hold, before, outgoing.verify(files.source_root()), files,
                           pins.pop_all(), writer_stores)

    def carry(
        self, pending: tuple[Carry, ...], staged: TargetStack,
        reconcile_arguments: tuple[str, ...] = (),
    ) -> CarriedPass:
        """One migration sequence for rehearsal and the backed-up live bus."""
        with self.pins:
            steps = [StepRun(step.declared_name, carried) for step, carried in zip(
                pending, staged.call_steps(pending, MigrateOperation(apply=True)), strict=True)]
            staged.probe(WriterOwnedOpeningProbe(
                self.files, self.writer_stores,
                scratch=StorageRule.load(self.files.source_root()).scratch_base))
            reconciled = staged.cli(self.root, ReconcileStoresCliCommand, *reconcile_arguments)
            steps.append(StepRun(ReconcileStoresCliCommand.declared_name, Carried(
                len(reconciled.rewritten), rewritten=reconciled.rewritten), reconciled.differences))
            declared = tuple(steps)
            with AfterMigrationFileScanPhase().running(staged.commands.clock):
                files = carried(self.files, self.before, declared,
                                RehearsalFiles.declared(declared), self.writer_stores)
        passed = CarriedPass(declared, files, staged.verify(self.root))
        passed.require_read(self.read)
        return passed


class ChangedInstall(ExistingBusInstall[RehearsedFiles]):
    def rehearsal(self, practice: PracticeBus, reconciled: tuple[Path, ...]) -> CarriedRehearsal:
        copied = practice.copy.path
        files = practice.copy.request
        home = practice.scratch / "home"
        RehearsalHome(home).prepare()
        (home / ".claude").symlink_to(Path.home() / ".claude")
        stack = replace(self.staged, home=home)
        pending = tuple(replace(step, files=files, spill_dir=practice.spill_dir)
                        for step in self.pending)
        inputs = practice.select(self.pending, reconciled)
        # The live install's stop reads the root with the outgoing runtime before the target
        # writes anything (OwnersStopped.stop); the copy is already the target's (its copy
        # retired processes), so the rehearsal rehearses that read on the same untouched root.
        self.installed.running_owners(self.root)
        maintenance = MaintenanceBarrier(RegistryStore.at(copied).path)
        hold = maintenance.retarget(maintenance.begin(MaintenanceOperator.current()), stack.runtime)
        with hold.holding(), stack.borrowing(
            Carry.writer_declarations(pending), files,
        ) as stack:
            migration = PreparedMigration.capture(hold, self.installed, files, pending)
            passed = migration.carry(pending, stack)
            passed = passed.after_acceptance(pending, stack)
        maintenance.clear(hold)
        return passed.extended(CarriedRehearsal, copy=practice.copy.measurement, inputs=inputs,
                               practice_root=copied)

    def uncopied(self) -> UncopiedRehearsal:
        return UncopiedRehearsal()

    def live(self, rehearsal: RehearsedFiles, report: InstallReport) -> CarriedRun:
        files = LiveFilesRequest(self.root)
        pending = tuple(replace(step, files=files) for step in self.pending)
        expected = frozenset(rehearsal.files.names) | frozenset(rehearsal.inputs)
        resources = InstallationFiles(files).named_files(expected)
        selected = tuple(files.location(resource) for resource in resources)
        with RestoreSpaceBackupPhase().running(self.staged.commands.clock):
            restore = RestoreSpace.measure(max(
                rehearsal.files.restore_bytes,
                sum(path.stat().st_size for path in selected if path.exists()),
            ), self.root.parent)
            restore.require()
        with self.staged.services_stopped(self.installed) as stopped, ExitStack() as borrowed:
            # The install's start holds the root and stopped its owners (owners_stopped).
            # The carried stores' writer locks span carry, publish and input retirement only:
            # services restart after they are released, on success and on restore alike,
            # because a restarted connector's serving probe reads those stores.
            staged = borrowed.enter_context(self.staged.borrowing(
                Carry.writer_declarations(pending), files))
            maintenance = MaintenanceBarrier(RegistryStore.at(self.root).path)
            holder = ExitStack()
            try:
                try:
                    planned = self.staged.cli(
                        self.root, PlannedReconcileCliCommand, "--carrying",
                        *(store.declared_name for store in Carry.writer_declarations(self.pending)),
                    )
                    unrehearsed = sorted(
                        frozenset(planned.rewritten) - frozenset(rehearsal.files.names))
                    if unrehearsed:
                        raise UpgradeRefused(
                            f"Reconcile would rewrite files the rehearsal did not: {unrehearsed}")
                    carry_files = frozenset(
                        resource.path for step in pending
                        for resource in InstallationFiles(files).owned_files(step.input_files()))
                    omitted = (frozenset(planned.rewritten)
                               - frozenset(planned.backup_files) - carry_files)
                    selected = tuple(files.location(resource) for resource in resources
                                     if resource.path not in omitted)
                    migration = PreparedMigration.capture(
                        maintenance.held_by(MaintenanceOperator.current()), self.installed,
                        files, pending)
                    # A failure before the carry still releases the pins.
                    holder.push(migration.pins)
                    backup, selected_route = self.backed_up(selected)
                except BaseException as error:
                    with AbortMaintenancePhase().running(self.staged.commands.clock):
                        report.owners.release()
                    print(
                        f"install: aborted before the backup ({type(error).__name__}: {error}); "
                        "maintenance cleared; owners start on the installed runtime",
                        file=sys.stderr)
                    raise
                try:
                    self.checkout_target()
                    passed = migration.carry(pending, staged, rehearsal.reconcile_arguments())
                    passed.files.require_rehearsal(rehearsal.files)
                    self.publish(backup, selected_route)
                    retirement = tuple(replace(
                        step, spill_dir=backup.path,
                    ) for step in self.pending)
                    passed = passed.after_acceptance(retirement, staged)
                    borrowed.close()
                    with ClearMaintenancePhase().running(self.staged.commands.clock):
                        report.owners.release()
                    restarted_services = stopped.start_on(self.staged)
                except BaseException as error:
                    print(f"install: install failed ({type(error).__name__}: {error}); "
                          "restoring original installation", file=sys.stderr)
                    # Until the outgoing runtime opens every restored store, any raise
                    # keeps the hold draining and starts no owner.
                    with report.owners.held_on_failure():
                        # Only the services this run stopped may write the root on its behalf.
                        HostService.stop_all(stopped.services)

                        def rehold(hold: MaintenanceState) -> None:
                            """Keep the caller's current hold active through the restore."""
                            holder.close()
                            holder.enter_context(hold.holding())

                        hold = report.owners.held_for_restore(maintenance)
                        rehold(hold)
                        hold = backup.restore(partial(self.installed.restore_stores, hold))
                        rehold(hold)
                        head = self.installed.commands.git(
                            self.checkout, "rev-parse", "HEAD").strip()
                        if head != self.current:
                            with RestoredCheckoutPreparePhase().running(self.staged.commands.clock):
                                self.installed.commands.git(
                                    self.checkout, "reset", "-q", "--keep", self.current)
                                Checkout(self.checkout).update_submodules()
                        self.installed.publish(self.root)
                        self.installed.require_opens(self.root)
                    holder.close()
                    report.owners.release()
                    print(f"install: restored after failure ({type(error).__name__}: {error}); "
                          "original runtime selected; owners start on it; "
                          f"backup: {backup.description}",
                          file=sys.stderr)
                    # Only after the bus is back: the restored lock may itself fail to sync,
                    # and a test interpreter must never stop the original bus from reopening.
                    self.installed.sync_test_environment(Checkout(self.checkout))
                    raise InstallRolledBack(
                        error, backup.description,
                        runtime=self.installed.runtime) from error
                # Owner startup is reported per owner and never rolls the install back.
                report.writer = RuntimeWriter(self.root, self.staged)
                started = report.owners.published_on(self.staged, self.root)
                with BackupRetirePhase().running(self.staged.commands.clock):
                    retired_backups = backup.retain(self.spill_dir)
                return passed.extended(
                    CarriedRun, stopped=tuple(report.owners.stopped), services=restarted_services.services,
                    started=started, restore_space=restore, backup=backup.report(),
                    retired_backups=retired_backups)
            finally:
                holder.close()


class UnchangedInstall(ExistingBusInstall[UnchangedRehearsal]):
    """The checkout already sits at the target and the relocked lock is the installed one:
    nothing to rehearse or carry; its owners start again when the install's hold clears."""

    def rehearsal(self, practice: PracticeBus, reconciled: tuple[Path, ...]) -> UnchangedRehearsal:
        return UnchangedRehearsal()

    def uncopied(self) -> UnchangedRehearsal:
        return UnchangedRehearsal()

    def live(self, rehearsal: UnchangedRehearsal, report: InstallReport) -> UnchangedRun:
        self.installed.publish(self.root)
        # The staged stack is the installed runtime here; its worker is already running.
        report.writer = RuntimeWriter(self.root, self.staged)
        return UnchangedRun()


class FreshInstall(Install[FreshRehearsal]):
    """Nothing was ever written at the root: no carry, rehearsal, hold or owner to restart.
    The target's source creates the bus already in its format and routes to it."""

    @classmethod
    def rehearsed(cls, checkout: Path, root: Path, current: str, target: str,
                  chain: CarryChain, installed: Stack, staged: TargetStack, tree: TargetTree,
                  installer: InstallerChoice, spill_dir: Path,
                  *, lifetime: ExitStack) -> tuple[Install, Rehearsal]:
        """Nothing at the root to copy, so nothing is pending."""
        install = cls(checkout, root, current, target, chain, (), installed, staged,
                      tree, installer, spill_dir)
        return install, install.rehearsal()

    @staticmethod
    def initial_writer(root: Path, installed: Stack) -> RootWriter:
        """A fresh bus has nowhere to publish a start message yet."""
        return UnpostedWriter()

    def rehearsal(self) -> FreshRehearsal:
        return FreshRehearsal()

    def live(self, rehearsal: FreshRehearsal, report: InstallReport) -> CreatedRun:
        self.checkout_target()
        RootRuntimeStore.at(self.root).adopt(self.staged.runtime)
        RegistryStore.at(self.root).prepare_native_root()
        report.writer = RuntimeWriter(self.root, self.staged)
        backup, selected_route = self.backed_up(())
        with self.staged.services_stopped(self.installed) as stopped:
            try:
                route = self.publish(backup, selected_route)
                services = stopped.start_on(self.staged)
            except BaseException:
                HostService.stop_all(stopped.services)
                backup.restore_route()
                self.installed.publish(self.root)
                raise
            with BackupRetirePhase().running(self.staged.commands.clock):
                backup.retain(self.spill_dir)
            return CreatedRun(services.services, route)


class RetiringInstall(FreshInstall):
    """The bus at the root is runtime state the target cannot carry: its owners stop, it
    moves aside intact, and a fresh bus takes its place."""

    def rehearsal(self) -> RetiringRehearsal:
        return RetiringRehearsal()

    def live(self, rehearsal: FreshRehearsal, report: InstallReport) -> RetiredRun:
        retired = self.root.with_name(f"{self.root.name}.retired-{time.strftime('%Y%m%dT%H%M%S')}")
        self.root.rename(retired)
        report.owners.retired()
        return super().live(rehearsal, report).extended(
            RetiredRun, stopped=tuple(report.owners.stopped), retired=retired)


    @classmethod
    @contextmanager
    def owners_stopped(cls, root: Path, installed: Stack,
                       staged: TargetStack) -> Iterator[OwnersStopped]:
        owners = OwnersStopped()
        with owners.given_back_on(installed, root):
            owners.stop(installed, root)
            yield owners
