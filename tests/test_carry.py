"""The carry family: one chain of idempotent steps whose dry runs say what a bus still needs."""


import json
import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
from agent_comms_project import AgentCommsProject
from cutover.carry_install_resume_routing import InstallResumeRouting, StoredThreadRow
from nominal_refactor_advisor import audit

import fixture_git
from agent_comms.cli_bridges.bridge_pause import SessionBridgeResumes
from agent_comms.cli_verbs.cli_command import TargetBatchResult
from agent_comms.cli_verbs.stop import StopCliCommand
from agent_comms.comms import wire
from agent_comms.coordination.coordinator import Coordination
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.launch_runtime import LaunchRuntime, RestoredRuntime
from agent_comms.execution.native_arguments import GivenArguments, GivenBinary
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.execution.root_runtime import RootRuntime, RootRuntimeStore
from agent_comms.installer.backup import StoreBackup, bus_files
from agent_comms.installer.carry import CarryChain, FinishedCarryStore
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.install_report import InstallReport
from agent_comms.installer.interpreter_operation import InstallClock, TargetProgram
from agent_comms.installer.practice import PracticeCopy
from agent_comms.installer.probes.carry import Carried, Carry, MigrateOperation
from agent_comms.installer.probes.commands import CliOutput, CliUndecodableError
from agent_comms.installer.refusals import InterpreterWorkerDied, UpgradeRefused
from agent_comms.installer.runtime_resolution import RuntimeResolution
from agent_comms.installer.target_tree import STEPS, TargetTree
from agent_comms.installer.upgrade import (
    ExistingBusInstall,
    PreparedMigration,
    UnchangedInstall,
    carried,
)
from agent_comms.installer.upgrade_phases import (
    OwnersStopped,
    PracticeBus,
    Stack,
    TargetStack,
)
from agent_comms.installer.upgrade_records import (
    RehearsalFiles,
    StepRun,
    UnchangedRehearsal,
)
from agent_comms.messaging.routing import PendingInstallResume
from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.planning.goal_ledger import StorageUncertainError
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.registry_tables import RegistryRowStore, RegistryThreads
from agent_comms.registry.thread_status import RunningThreadStatus
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.storage.locked_store import LiveFilesRequest
from agent_comms.storage.maintenance_barrier import (
    DrainingPhase,
    MaintenanceBarrier,
    MaintenanceOperator,
    ReadyPhase,
)
from conftest import ledger_one_failure_short
from native_backend_fixture import NativeBackendFixture, native_backend_fixture

REPO = Path(__file__).resolve().parents[1]


def step_source() -> str:
    return (
        "from agent_comms.installer.probes.carry import Carried, Carry\n\n"
        "class Step(Carry):\n"
        "    opened_files = ()\n"
        "    def carry(self, *, apply):\n        return Carried(0)\n"
    )


class Repository:
    def __init__(self, path: Path):
        self.path = path
        self.git("init", "-q")

    def git(self, *args: str) -> str:
        return fixture_git.run(self.path, *args)

    def commit(self, steps: dict[str, str | None]) -> str:
        """One commit per step, in order, as the main line adds steps one at a time."""
        for name, source in steps.items() or [(None, None)]:
            if name is not None:
                path = self.path / STEPS / f"{name}.py"
                if source is None:
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(source)
            self.git("add", "--all")
            self.git("commit", "-qm", f"step {name}")
        return self.git("rev-parse", "HEAD")


def record_source(version: int, fields: str) -> str:
    return ("from dataclasses import dataclass\nfrom typing import Annotated, ClassVar\n"
            "from agent_comms.nominal.field_codec import Id128, Id128Text\n\n"
            "class RootKind(Id128):\n    \"\"\"Another kind written in the same spelling.\"\"\"\n\n"
            f"@dataclass(frozen=True)\nclass Record:\n    version: ClassVar[int] = {version}\n{fields}")


def uncarried_keys(counted) -> set[tuple[str, str]]:
    """The records a change left uncarried, each with the first key that stopped it reading; the
    base counts each at zero so the gate reports growth by name."""
    base, head = counted
    assert base == dict.fromkeys(head, 0) and set(head.values()) <= {1}
    return {(count.record, count.key) for count in head}


RECORD = "agent_comms.record.Record"
PLAIN = "    root: str\n"
SPELLED = "    root: Annotated[str, Id128Text]\n"


@pytest.mark.refactor_guard
@pytest.mark.parametrize("before, version, fields, step, uncarried", [
    (PLAIN, 1, PLAIN + "    label: str\n", {}, {(RECORD, "required")}),
    (PLAIN, 2, PLAIN + "    label: str\n", {}, {(RECORD, "required")}),
    (PLAIN, 2, PLAIN + "    label: str\n", {"carry_record": step_source()}, set()),
    (PLAIN, 1, PLAIN + "    kind: ClassVar[str] = 'x'\n", {}, set()),
    (SPELLED, 1, "    root: RootKind\n", {}, set()),
    (PLAIN, 1, SPELLED, {}, {(RECORD, "root")}),
])
def test_a_stored_record_format_change_bumps_its_version_and_ships_a_carry(
        tmp_path, before, version, fields, step, uncarried):
    repo = Repository(tmp_path)
    AgentCommsProject(REPO).extract("HEAD", tmp_path, "src/agent_comms", "tools/stored_formats.py")
    record = tmp_path / "src" / "agent_comms" / "record.py"
    record.write_text(record_source(1, before))
    base = repo.commit({})
    record.write_text(record_source(version, fields))
    head = repo.commit(step)
    changed = {"src/agent_comms/record.py"}
    assert uncarried_keys(audit.project_measures.UncarriedRecordFormat.counted(
        AgentCommsProject(tmp_path), base, head, changed, "src/agent_comms")) == uncarried


SHARED = ("from dataclasses import dataclass\nfrom typing import Annotated, ClassVar\n"
          "from agent_comms.nominal.field_codec import WireOmitDefault\n\n"
          "@dataclass(frozen=True)\nclass Choice:\n    repository: str\n    path: str\n\n"
          "@dataclass(frozen=True)\nclass Pair:\n    left: str\n    right: str\n    label: str\n\n"
          "@dataclass(frozen=True, kw_only=True)\nclass Record:\n    version: ClassVar[int] = 1\n")
PAIRS = "    first: Pair\n    second: Pair\n"
CHOICES = "    choices: Annotated[tuple[Choice, ...], WireOmitDefault()] = ()\n"


@pytest.mark.refactor_guard
@pytest.mark.parametrize("head, uncarried", [
    (SHARED + CHOICES + PAIRS, set()),
    (SHARED.replace("label: str", "label: int") + CHOICES + PAIRS, {(RECORD, "first")}),
    (SHARED + CHOICES.replace(" = ()", "") + PAIRS, {(RECORD, "required")}),
], ids=["optional-new-type", "changed-shared-type", "required-new-field"])
def test_a_new_shared_type_never_reads_as_a_renamed_stored_field(tmp_path, head, uncarried):
    """#3999: FieldCodec numbers a schema's shared definitions in the order a build meets them,
    so an optional field of a new type, rendered first, renumbered Pair's reference from d0 to
    d1 while every stored record still decodes. The reader inlines its definitions; a newly
    required field or a changed shared type still needs a carry."""
    repo = Repository(tmp_path)
    AgentCommsProject(REPO).extract("HEAD", tmp_path, "src/agent_comms", "tools/stored_formats.py")
    record = tmp_path / "src" / "agent_comms" / "record.py"
    record.write_text(SHARED + PAIRS)
    base = repo.commit({})
    record.write_text(head)
    tested = repo.commit({})
    assert uncarried_keys(audit.project_measures.UncarriedRecordFormat.counted(
        AgentCommsProject(tmp_path), base, tested, {"src/agent_comms/record.py"}, "src/agent_comms",
    )) == uncarried


def test_a_store_compares_by_its_rows_and_not_by_its_companion_files(tmp_path):
    store = tmp_path / "todos.sqlite3"
    with closing(sqlite3.connect(store)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE todo (id)")
        db.execute("INSERT INTO todo VALUES (1)")
        db.commit()
    before = bus_files(LiveFilesRequest(tmp_path))
    with closing(sqlite3.connect(store, autocommit=True)) as opened:
        opened.execute("BEGIN IMMEDIATE")
        opened.execute("ROLLBACK")
        assert {"todos.sqlite3-wal", "todos.sqlite3-shm"} <= {path.name for path in tmp_path.iterdir()}
        steps = (StepRun("carry_nothing", Carried(0)),)
        assert carried(LiveFilesRequest(tmp_path), before, steps, RehearsalFiles.declared(steps)) == (
            RehearsalFiles(1, 0, (), 0))
        opened.execute("UPDATE todo SET id = 2")
        with pytest.raises(UpgradeRefused):
            carried(LiveFilesRequest(tmp_path), before, steps, RehearsalFiles.declared(steps))


@pytest.fixture
def stack(tmp_path):
    """CLI children keep the test's source path rather than an editable install's checkout."""
    with InstallCommands() as commands:
        yield Stack(REPO, commands, home=tmp_path,
                    runtime=RestoredRuntime(LaunchRuntime.running().interpreter))


@pytest.fixture(scope="module")
def noisy_step(tmp_path_factory):
    tree = TargetTree(tmp_path_factory.mktemp("noisy-step"), "noisy-step", repo=REPO)
    (tree.path / "tools" / "cutover").mkdir(parents=True)
    (tree.path / "tools" / "cutover" / "__init__.py").touch()
    (tree.path / "src").symlink_to(REPO / "src", target_is_directory=True)
    module = tree.path / "tools" / "cutover" / "carry_noisy.py"
    module.write_text(
        "from pathlib import Path\n"
        "from agent_comms.installer.probes.carry import Carry, Carried\n"
        "class Noisy(Carry):\n"
        "    opened_files = ()\n"
        "    def carry(self, *, apply):\n"
        "        import atexit\n"
        "        atexit.register(print, 'diagnostic after the answer')\n"
        "        if apply:\n"
        "            (self.root / 'saved').write_text('migrated')\n"
        "            if (self.root / 'fail').exists():\n"
        "                raise RuntimeError('failed after changing the saved file')\n"
        "        return Carried(1, {'applied': apply}, (Path('saved'),))\n"
    )
    # The parent needs only the selected step's identity; its implementation is loaded
    # by the worker from the target tree.
    class Noisy(Carry):
        @classmethod
        def module(cls):
            return module

        opened_files = ()

        def carry(self, *, apply):
            raise AssertionError("The selected interpreter executes the carry, never its caller")

    return tree, Noisy


@pytest.fixture
def staged(stack, noisy_step):
    """The runtime built from the noisy tree takes its carry steps from that tree."""
    tree, _ = noisy_step
    return stack.extended(TargetStack, program=TargetProgram(tree.steps_package))


def test_step_answers_are_separate_from_diagnostics_and_keep_their_types(
        staged, tmp_path, noisy_step):
    """Every invocation crosses the real worker process, including a noisy migration."""
    _, step = noisy_step
    root = tmp_path / "bus"
    root.mkdir()
    request = step(LiveFilesRequest(root), tmp_path / "spill")
    assert staged.call_steps((request,), MigrateOperation(False)) == (
        Carried(1, {"applied": False}, (Path("saved"),)),)
    assert not (root / "saved").exists()
    assert staged.call_steps((request,), MigrateOperation(True)) == (
        Carried(1, {"applied": True}, (Path("saved"),)),)
    assert (root / "saved").read_text() == "migrated"


def test_a_bus_dry_runs_only_the_steps_it_has_not_finished(staged, tmp_path, noisy_step):
    """A step's own dry run still says work remains, so a skipped run proves the record
    answered; the record keeps a step that has since left the tree."""
    _, step = noisy_step
    root = tmp_path / "bus"
    root.mkdir()
    practice = PracticeBus(tmp_path, PracticeCopy(root, tmp_path / "copy"), root,
                           tmp_path / "spill", InstallClock())
    chain = CarryChain((step,))
    with InstallClock().selected():
        assert practice.pending(chain, staged) == (step,)
        chain.finish_at(root)
        assert practice.pending(chain, staged) == ()
    CarryChain(()).finish_at(root)
    assert FinishedCarryStore.at(root).read().steps == (step.declared_name,)


def test_a_backup_undoes_a_real_worker_failure(comms, staged, noisy_step):
    _, step = noisy_step
    saved = comms.root / "saved"
    saved.write_text("original")
    (comms.root / "fail").touch()
    maintenance = MaintenanceBarrier(RegistryStore.at(comms.root).path)
    hold = maintenance.begin(MaintenanceOperator.current())
    with hold.holding():
        backup = StoreBackup.take(
            comms.root, comms.root / "no-route", (saved,), comms.root.parent / "spill")
        migration = PreparedMigration.capture(hold, staged, LiveFilesRequest(comms.root))
        with pytest.raises(UpgradeRefused, match="failed after changing the saved file"):
            migration.carry((step(LiveFilesRequest(comms.root), comms.root.parent / "spill"),), staged)
        assert saved.read_text() == "migrated"
        hold = backup.restore(partial(staged.restore_stores, hold))
        assert saved.read_text() == "original"
        with hold.holding():
            assert staged.verify(comms.root) == migration.read
    maintenance.clear(hold)


def held_owners(maintenance: MaintenanceBarrier, hold, started: list[str]) -> OwnersStopped:
    """Owners stopped under ``hold``: their release clears it and their exit starts them."""
    owners = OwnersStopped()
    owners.give_back.callback(started.append, "owners")
    owners.hold.callback(maintenance.clear, hold)
    return owners


def test_a_rollback_holds_the_root_until_every_store_opens_under_its_runtime(
        comms, staged, noisy_step):
    """A failed carry undone by its backup opens under the outgoing runtime; a store left in
    another shape (install 13's short ledger) is named, keeps the hold and starts no owner."""
    _, step = noisy_step
    saved = comms.root / "saved"
    saved.write_text("original")
    (comms.root / "fail").touch()
    maintenance = MaintenanceBarrier(RegistryStore.at(comms.root).path)
    hold = maintenance.begin(MaintenanceOperator.current())
    started: list[str] = []
    owners = held_owners(maintenance, hold, started)
    with hold.holding():
        backup = StoreBackup.take(
            comms.root, comms.root / "no-route", (saved,), comms.root.parent / "spill")
        migration = PreparedMigration.capture(hold, staged, LiveFilesRequest(comms.root))
        with pytest.raises(UpgradeRefused):
            migration.carry((step(LiveFilesRequest(comms.root), comms.root.parent / "spill"),), staged)
        with owners.held_on_failure():
            hold = backup.restore(partial(staged.restore_stores, hold))
            outgoing = replace(staged, runtime=RootRuntimeStore.at(comms.root).read().runtime())
            with hold.holding():
                outgoing.require_opens(comms.root)
        with hold.holding():
            ledger_one_failure_short(comms.root)
            with pytest.raises(UpgradeRefused, match="goal_attempts.sqlite3"):
                with owners.held_on_failure():
                    outgoing.require_opens(comms.root)
    owners.release()
    owners.give_back.close()
    assert started == []
    assert maintenance.read().phase is DrainingPhase
    maintenance.clear(hold)


def test_a_restore_after_the_release_ends_the_hold_it_took(comms):
    """An install releases its hold before it restarts its services, so a service that does
    not serve again finds the root open: the restore takes a new hold, and the release after
    it must end that one. Install 9bede72a3 left it held, the restart of its own owners was
    refused, and the fleet stayed down until the installer exited."""
    maintenance = MaintenanceBarrier(RegistryStore.at(comms.root).path)
    operator = MaintenanceOperator.current()
    owners = OwnersStopped()
    maintenance.begin(operator)
    owners.hold.callback(maintenance.released_by, operator)
    owners.release()
    assert maintenance.read().phase is ReadyPhase

    owners.held_for_restore(maintenance)
    assert maintenance.read().phase is DrainingPhase
    owners.release()
    assert maintenance.read().phase is ReadyPhase
    generation = maintenance.read().generation
    owners.release()
    assert maintenance.read().generation == generation


def test_an_unchanged_install_opens_the_bus_before_its_bridges_resume(comms, staged):
    """A resumed bridge serves its socket only once the bus opens (MessageBus.when_open),
    so every exit of the live step clears the hold before bridges.confirm waits on it:
    install 66c36dea republished 513d7f794 and sat 604 s on a socket its own hold forbade.
    The editable stack refuses to publish, the exit this run takes."""
    maintenance = MaintenanceBarrier(RegistryStore.at(comms.root).path)
    started: list[str] = []
    hold = maintenance.retarget(maintenance.begin(MaintenanceOperator.current()), staged.runtime)
    report = InstallReport()
    report.owners = held_owners(maintenance, hold, started)
    report.owners.hold.enter_context(hold.holding())
    install = UnchangedInstall(
        comms.root, comms.root, "a" * 40, "a" * 40, None, (), staged, staged, None, None,
        comms.root.parent / "spill")
    with pytest.raises(InterpreterWorkerDied, match="Editable Core cannot publish"):
        install.install(UnchangedRehearsal(), SessionBridgeResumes(), report)
    assert not maintenance.read().turn_pending
    report.owners.give_back.close()
    assert started == ["owners"]


def test_a_restore_that_fails_midway_keeps_the_hold(comms, staged, noisy_step):
    """An undo that raises after restoring some stores never reaches the opening check;
    the hold stays draining and no owner starts on the half-restored root."""
    _, step = noisy_step
    first, second = comms.root / "a-saved", comms.root / "saved"
    for path in (first, second):
        path.write_text("original")
    (comms.root / "fail").touch()
    maintenance = MaintenanceBarrier(RegistryStore.at(comms.root).path)
    hold = maintenance.begin(MaintenanceOperator.current())
    started: list[str] = []
    owners = held_owners(maintenance, hold, started)
    with hold.holding():
        backup = StoreBackup.take(
            comms.root, comms.root / "no-route", (first, second), comms.root.parent / "spill")
        migration = PreparedMigration.capture(hold, staged, LiveFilesRequest(comms.root))
        with pytest.raises(UpgradeRefused):
            migration.carry((step(LiveFilesRequest(comms.root), comms.root.parent / "spill"),), staged)
        first.write_text("carried")
        (backup.data_root / second.name).unlink()
        with pytest.raises(FileNotFoundError):
            with owners.held_on_failure():
                hold = backup.restore(partial(staged.restore_stores, hold))
                with hold.holding():
                    staged.require_opens(comms.root)
    assert first.read_text() == "original"
    assert second.read_text() == "migrated"
    owners.release()
    owners.give_back.close()
    assert started == []
    assert maintenance.read().phase is DrainingPhase
    maintenance.clear(hold)


def test_restart_selection_uses_receiving_declaration_with_connected_cli_inbox(comms, stack):

    process = ProcessIdentity.capture(os.getpid())
    native = comms.registry.declare(replace(NativeThread(
        'native-copy', frozenset(), Checkout(comms.root)), process_identity=process))
    external = comms.registry.declare(ExternalThread(
        'cli-inbox-copy', frozenset(), Checkout(comms.root)))
    with comms.registry.external_process(external.name, process):
        assert stack.running_owners(comms.root) == [native.name]
        comms.registry.require_member(native.name, NativeThread)
        with pytest.raises(ValueError):
            comms.registry.require_member(external.name, NativeThread)


def test_owner_stop_batch_reports_refusal_after_stopping_available_owners(comms, stack):
    names = ["failed", "other", "last"]
    for name in names[1:]:
        comms.registry.declare(
            NativeThread(name, frozenset(), Checkout(comms.root)), RunningThreadStatus()
        )

    # A missing target must not prevent the batch from stopping its available owners.
    with pytest.raises(UpgradeRefused, match="failed"):
        for outcome in stack.owners(comms.root, StopCliCommand, names):
            outcome.require_success(UpgradeRefused)
    saved = comms.registry.snapshot()
    assert all(saved.status(name).stopped_items(True) for name in names[1:])


async def test_the_install_start_stops_owners_under_its_hold(
    tmp_path, stack, native_runtime_package, source_programs,
):
    """An actual logical owner retires under the install hold without killing a fake PID."""

    source_programs.bind(tmp_path)
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        comms = wire(native.root)
        maintenance = MaintenanceBarrier(RegistryStore.at(comms.root).path)
        with LaunchRoot.from_path(comms.root).selected():
            comms.registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
            await Coordination.run_worker(partial(
                comms.owners.start_many, ("worker",), agent_bin=GivenBinary("pi"),
                agent_args=GivenArguments(NativeBackendFixture.native_arguments()),
            ))
            original = comms.registry.require("worker")

            def stop_under_hold():
                with ExistingBusInstall.owners_stopped(comms.root, stack, stack) as owners:
                    assert owners.stopped == ["worker"]
                    assert stack.running_owners(comms.root) == []
                    assert not comms.registry.require("worker").process_alive
                    assert maintenance.read().phase is DrainingPhase
                    owners.retired()
                    owners.release()
                    assert maintenance.read().phase is ReadyPhase

            await Coordination.run_worker(stop_under_hold)
            assert not original.process_alive


def test_a_command_line_that_dies_before_answering_refuses_with_its_own_error():
    """Install 14: the outgoing runtime's stop crashed opening its ledger and printed nothing;
    the refusal names the crash instead of an empty document."""
    died = CliOutput(1, "", "StorageUncertainError: Unsupported goal attempt schema")
    with pytest.raises(CliUndecodableError, match=StorageUncertainError.__name__):
        died.answer(TargetBatchResult)


def test_upgrade_refuses_at_start_without_its_own_uv(stack):
    """The installer names its own uv, even when no installed runtime exists."""
    assert not stack.uv.exists()
    with pytest.raises(UpgradeRefused):
        stack.require_uv()



def bus_installed_at(root: Path, commit: str) -> Path:
    """A bus whose runtime was built from ``commit``, as an install leaves it."""
    prefix = root.parent / f"runtime-{commit[:12]}"
    prefix.mkdir(parents=True)
    record = RuntimeResolution(core_commit=commit, packages={})
    (prefix / "build.json").write_text(record.model_dump_json())
    RootRuntimeStore.at(root).replace(RootRuntime(prefix))
    return root


ORIGINAL = record_source(1, "    original: str\n")


def started_history(tmp_path: Path) -> tuple[Path, Repository, Path, str]:
    """A checkout whose first commit holds a stored format and the carry step that made it."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    repository = Repository(checkout)
    format_source = checkout / "stored_format.py"
    format_source.write_text(ORIGINAL)
    return checkout, repository, format_source, repository.commit({"carry_first": step_source()})


def retired_refusal(before: str, step: str, deleting: str) -> str:
    return ("install: refused: "
            f"This bus was last installed at {before[:12]} and never ran 1 retired carry step(s): "
            f"tools/cutover/{step}.py (deleted by {deleting[:12]}; install {deleting[:12]}^ first)")


def test_an_install_refuses_a_bus_that_never_held_a_retired_step(tmp_path: Path) -> None:
    """Laptop, 10-24: its bus was built at f3194f95f while `git pull` had moved the checkout
    to 456726ace, past the 37 steps that bus never ran. The guard asks the bus, not HEAD."""
    checkout, repository, format_source, before = started_history(tmp_path)
    format_source.write_text(record_source(2, "    renamed: str\n"))
    held = repository.commit({"carry_retired": step_source()})
    target = repository.commit({"carry_retired": None})
    assert repository.git("rev-parse", "HEAD") == target

    CarryChain.require_crossed(checkout, bus_installed_at(tmp_path / "held/bus", held), target)
    stale = bus_installed_at(tmp_path / "before/bus", before)
    with pytest.raises(UpgradeRefused) as refused:
        CarryChain.require_crossed(checkout, stale, target)
    assert str(refused.value) == retired_refusal(before, "carry_retired", target)


@pytest.mark.parametrize("repetitions", (1, 2))
@pytest.mark.parametrize("later_change", (False, True))
@pytest.mark.parametrize("earlier_change", (False, True))
def test_a_fully_reverted_source_interval_owes_no_retired_carry(
    tmp_path: Path, repetitions: int, later_change: bool, earlier_change: bool,
) -> None:
    checkout, repository, format_source, before = started_history(tmp_path)
    if earlier_change:
        (checkout / "unrelated.py").write_text("class EarlierDisplayLabel: pass\n")
        repository.commit({})
    cancelled = []
    for index in range(repetitions):
        original_tree = repository.git("rev-parse", "HEAD^{tree}")
        format_source.write_text(record_source(2, "    renamed: str\n"))
        cancelled.append(repository.commit({f"carry_temporary_{index}": step_source()}))
        format_source.write_text(ORIGINAL)
        reverted = repository.commit({f"carry_temporary_{index}": None})
        cancelled.append(reverted)
        assert repository.git("rev-parse", f"{reverted}^{{tree}}") == original_tree
    target = reverted
    if later_change:
        (checkout / "unrelated.py").write_text("class DisplayLabel: pass\n")
        target = repository.commit({})
    root = bus_installed_at(tmp_path / "before/bus", before)
    installed = RootRuntimeStore.at(root).read()
    assert not CarryChain.effective_revisions(checkout, before, target).intersection(cancelled)
    CarryChain.require_crossed(checkout, root, target)
    assert RootRuntimeStore.at(root).read() == installed
    assert not FinishedCarryStore.at(root).path.exists()


def test_a_new_retirement_after_a_reverted_interval_still_refuses(tmp_path: Path) -> None:
    checkout, repository, format_source, before = started_history(tmp_path)
    format_source.write_text(record_source(2, "    renamed: str\n"))
    repository.commit({"carry_cancelled": step_source()})
    format_source.write_text(ORIGINAL)
    reverted = repository.commit({"carry_cancelled": None})
    format_source.write_text(record_source(3, "    current: str\n"))
    repository.commit({"carry_required": step_source()})
    target = repository.commit({"carry_required": None})
    root = bus_installed_at(tmp_path / "before/bus", before)
    assert reverted not in CarryChain.effective_revisions(checkout, before, target)
    with pytest.raises(UpgradeRefused) as refused:
        CarryChain.require_crossed(checkout, root, target)
    assert str(refused.value) == retired_refusal(before, "carry_required", target)


def test_a_bus_installed_inside_a_reverted_interval_keeps_its_actual_revision(tmp_path: Path) -> None:
    checkout, repository, format_source, before = started_history(tmp_path)
    format_source.write_text(record_source(2, "    renamed: str\n"))
    held = repository.commit({"carry_retired": step_source()})
    format_source.write_text(ORIGINAL)
    target = repository.commit({"carry_retired": None})
    assert repository.git("rev-parse", f"{target}^{{tree}}") == repository.git(
        "rev-parse", f"{before}^{{tree}}")
    root = bus_installed_at(tmp_path / "held/bus", held)
    installed = RootRuntimeStore.at(root).read()
    assert held in CarryChain.effective_revisions(checkout, held, target)
    CarryChain.require_crossed(checkout, root, target)
    assert RootRuntimeStore.at(root).read() == installed


def test_an_earlier_retirement_survives_a_later_cancelled_interval(tmp_path: Path) -> None:
    """A later source loop must not erase a genuine missed migration before it."""
    checkout, repository, format_source, before = started_history(tmp_path)
    format_source.write_text(record_source(2, "    renamed: str\n"))
    repository.commit({"carry_required": step_source()})
    retired = repository.commit({"carry_required": None})
    (checkout / "temporary.py").write_text("class TemporaryDisplay: pass\n")
    repository.commit({"carry_cancelled": step_source()})
    (checkout / "temporary.py").unlink()
    target = repository.commit({"carry_cancelled": None})
    assert repository.git("rev-parse", f"{target}^{{tree}}") == repository.git(
        "rev-parse", f"{retired}^{{tree}}")
    root = bus_installed_at(tmp_path / "before/bus", before)
    with pytest.raises(UpgradeRefused) as refused:
        CarryChain.require_crossed(checkout, root, target)
    assert str(refused.value) == retired_refusal(before, "carry_required", retired)


def test_a_restored_carry_step_at_target_is_not_refused_as_skipped(tmp_path: Path) -> None:
    """Restoring a prematurely retired carry step lets an uncrossed host run it directly
    at its original chronological slot before steps added after its retirement."""
    checkout, repository, format_source, before = started_history(tmp_path)
    format_source.write_text(record_source(2, "    renamed: str\n"))
    repository.commit({"carry_restored": step_source()})
    repository.commit({"carry_restored": None})
    repository.commit({"carry_later": step_source()})
    target = repository.commit({"carry_restored": step_source()})

    stale = bus_installed_at(tmp_path / "before/bus", before)
    CarryChain.require_crossed(checkout, stale, target)

    restored_path = (checkout / STEPS / "carry_restored.py").resolve()
    later_path = (checkout / STEPS / "carry_later.py").resolve()

    class RestoredOrderingStep(Carry):
        opened_files = ()

        @classmethod
        def module(cls) -> Path:
            return restored_path

        def carry(self, *, apply: bool) -> Carried:
            return Carried(0)

    class LaterOrderingStep(Carry):
        opened_files = ()

        @classmethod
        def module(cls) -> Path:
            return later_path

        def carry(self, *, apply: bool) -> Carried:
            return Carried(0)

    assert CarryChain.at(checkout).steps == (RestoredOrderingStep, LaterOrderingStep)


def test_install_resume_routing_carries_retired_boolean_to_nominal_record(tmp_path: Path) -> None:
    """InstallResumeRouting rewrites retired install_resume_due rows idempotently."""
    source = tmp_path / "source"
    comms = wire(source)
    comms.registry.declare(ExternalThread("worker", frozenset(), Checkout(tmp_path)))
    column = FieldCodec.field_plan(RegistryThreads, "value")
    with (
        closing(RegistryRowStore.writer(source / "registry.sqlite3")) as db,
        RegistryRowStore.write_transaction(db),
    ):
        (row,) = [r for r in RegistryThreads.select(db, row_type=StoredThreadRow) if r.name == "worker"]
        payload = {**row.value, "install_resume_due": True}
        InstallResumeRouting(LiveFilesRequest(source), tmp_path / "spill").rewrite_stored(
            db, RegistryThreads, column, [(json.dumps(payload), "worker")]
        )

    root = tmp_path / "migrated"
    shutil.copytree(source, root)
    registry = root / "registry.sqlite3"
    step = InstallResumeRouting(LiveFilesRequest(root), tmp_path / "spill")

    dry_run = step.carry(apply=False)
    assert dry_run == Carried(1, detail={"threads": 1}, rewritten=())

    applied = step.carry(apply=True)
    assert applied == Carried(1, detail={"threads": 1}, rewritten=(Path("registry.sqlite3"),))
    assert wire(root).registry.require("worker").install_resume == PendingInstallResume()
    with closing(RegistryRowStore.read_snapshot(registry)) as db:
        (after,) = [r for r in RegistryThreads.select(db, row_type=StoredThreadRow) if r.name == "worker"]
    assert "install_resume_due" not in after.value

    rerun = step.carry(apply=True)
    assert rerun == Carried(0, detail={"threads": 0}, rewritten=())
