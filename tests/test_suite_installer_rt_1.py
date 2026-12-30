"""Consolidated installer behavioral regression suite (9 modules, 27 tests)."""

import json
from importlib.metadata import entry_points
from agent_comms.installer.harness_install import ClaudeCodeHarness
from pathlib import Path
import pytest
from agent_comms.cli_bridges.claude_protocol import PromptedSubagent
from agent_comms.cli_bridges.claude_session_state import (
    AnsweredSubagent,
    CallingSubagent,
)
from agent_comms.cli_bridges.claude_transcript import ClaudeTranscript
from agent_comms.installer.build_identity import RecordedBuildIdentity, RepositoryCommit
from agent_comms.installer.interpreter_operation import (
    PhaseTiming,
    StopServicesPhase,
    TreeClosePhase,
)
from agent_comms.installer.launch import InstallRun
from agent_comms.installer.logs import InstallLogs
from agent_comms.installer.request import InstallRequest
from agent_comms.installer.runtime_record import CorePackage
from agent_comms.installer.upgrade_records import FreshRehearsal, RehearsedUpgrade
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.registry.thread_identity import RecordedThreadIncarnation
from agent_comms.team.standing import ForkStalled, SlowInstallPhase
from agent_comms_hooks import SubagentId
from transcript_record_fixture import transcript_record
import os
from agent_comms.installer.backup import StoreBackup
import signal
import subprocess
import sys
from dataclasses import dataclass, replace
from agent_comms.comms import Comms, wire
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.installer.active_route import active_route_path
from agent_comms.installer.install_choices import RehearsalMode
from agent_comms.installer.install_report import InstallReport
from agent_comms.installer.probes.carry import Carried, Carry
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.installer.upgrade import upgrade
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.registry_store import RegistryStore
from agent_comms.registry.thread_text import GivenThreadText
from agent_comms.registry.threads import NativeThread
from agent_comms.storage.locked_store import InstallationFiles, LiveFilesRequest, RegistryFile
from bus_record_fixture import prepare_native_comms
from agent_comms.installer.probes.packages import PreparePackageProbe
from agent_comms.installer.runtime_preparation import RuntimePreparation
from agent_comms.installer.publication import RuntimePublication
from agent_comms.installer.runtime_resolution import RuntimeResolution
import ast
import shlex
from module_layers import OutgoingWire
import fixture_git
from agent_comms.cli_bridges.monitor import PauseSession
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.refusals import RuntimeWireChanged
from agent_comms.installer.upgrade_phases import Stack
from contextlib import closing
from typing import Annotated, ClassVar
from agent_comms.cli_support.cli_runtime import build_parser
from agent_comms.messaging.channel_targets import ChannelTarget, CommandTarget
from agent_comms.cli_verbs.planned_reconcile import PlannedReconcileCliCommand
from agent_comms.errors import RelationViolationError
from agent_comms.installer.practice import PracticeCopy
from agent_comms.installer.probes.carry import Carried, Carry, WriterOwnedOpeningProbe
from agent_comms.storage.locked_store import (
    LiveFilesRequest,
    RetainedCopyRequest,
    RootFile,
    SQLiteFile,
)
from agent_comms.storage.typed_table import (
    Column,
    DurableTables,
    SharedFileTables,
    TableSchema,
    TypedTable,
    WithoutRowid,
    WriterOwnedFile,
    WriterOwnedStore,
)


# --- test_claude_hook_install.py ---

FOREIGN = {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 -I guard.py"}]}


def commands(settings) -> dict[str, list[str]]:
    hooks = json.loads(settings.read_text())["hooks"]
    return {
        event: sorted(hook["command"] for entry in entries for hook in entry["hooks"])
        for event, entries in hooks.items()
    }


def test_install_adopts_untagged_copies_of_its_hooks_and_keeps_foreign_ones(tmp_path):
    settings = tmp_path / ".claude/settings.json"
    untagged: dict[str, list[dict[str, object]]] = {"PreToolUse": [FOREIGN]}
    scripts = entry_points(group="console_scripts")
    programs = ClaudeCodeHarness.hook_programs()
    for program in programs:
        entry = {key: value for key, value in program.entry(
            ClaudeCodeHarness.command(program, scripts)).items() if key != "writer"}
        for event in program.events:
            untagged.setdefault(event, []).append(entry)
    settings.parent.mkdir()
    settings.write_text(json.dumps({"hooks": untagged, "theme": "dark"}))

    ClaudeCodeHarness(tmp_path).configure()
    ClaudeCodeHarness(tmp_path).configure()

    expected: dict[str, list[str]] = {"PreToolUse": ["python3 -I guard.py"]}
    for program in programs:
        for event in program.events:
            expected.setdefault(event, []).append(ClaudeCodeHarness.command(program, scripts))
    assert commands(settings) == {event: sorted(found) for event, found in expected.items()}
    assert json.loads(settings.read_text())["theme"] == "dark"


# --- test_fork_stall.py ---

PROMPT = {"type": "user", "uuid": str(transcript_record("prompt")), "promptId": "p",
          "timestamp": "2026-10-30T10:00:00Z", "message": {"role": "user", "content": "find it"}}


CALL = {"type": "assistant", "uuid": str(transcript_record("call")),
        "timestamp": "2026-10-30T10:01:00Z",
        "message": {"content": [
            {"type": "thinking", "thinking": "", "signature": "s"},
            {"type": "text", "text": "Waiting for the run."},
            {"type": "tool_use", "id": "toolu_1", "name": "Bash",
             "input": {"command": "timeout 900 sleep 900", "description": "wait"}}]}}


RESULT = {"type": "user", "uuid": str(transcript_record("result")), "promptId": "p",
          "timestamp": "2026-10-30T10:16:00Z",
          "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "done"}]}}


ANSWER = {"type": "assistant", "uuid": str(transcript_record("answer")),
          "timestamp": "2026-10-30T10:17:00Z",
          "message": {"content": [{"type": "text", "text": "Found it."}]}}


INTERRUPTED = {"type": "user", "uuid": str(transcript_record("stop")), "promptId": "p",
               "timestamp": "2026-10-30T10:02:00Z",
               "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}


NOTE = {"type": "attachment", "uuid": str(transcript_record("note")),
        "timestamp": "2026-10-30T10:03:00Z", "attachment": {"type": "foreign"}}


def transcript(tmp_path: Path, *records: dict, partial: str = "") -> ClaudeTranscript:
    path = tmp_path / "agent-a24a52dcade3de78d.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in records) + partial)
    return ClaudeTranscript(path)


def test_a_fork_whose_newest_deciding_record_is_a_call_owes_its_next_step(tmp_path):
    progress = transcript(tmp_path, PROMPT, CALL, partial='{"type": "assist').progress()
    assert isinstance(progress, CallingSubagent)
    owed, = progress.owing()
    assert owed.call.arguments["command"] == "timeout 900 sleep 900"
    assert "timeout 900 sleep 900" in owed.doing(owed.at + 27 * 60)
    assert "27 min ago" in owed.doing(owed.at + 27 * 60)


def test_a_tool_result_still_owes_the_call_that_produced_it(tmp_path):
    assert isinstance(transcript(tmp_path, PROMPT, CALL, RESULT).progress(), CallingSubagent)


def test_a_prompted_fork_with_no_call_owes_its_first_one(tmp_path):
    progress = transcript(tmp_path, PROMPT).progress()
    assert progress == PromptedSubagent(progress.at)
    assert progress.owing() == (progress,)


@pytest.mark.parametrize("records", ((PROMPT, CALL, RESULT, ANSWER), (PROMPT, CALL, INTERRUPTED, NOTE)))
def test_an_answered_or_interrupted_fork_owes_nothing(tmp_path, records):
    progress = transcript(tmp_path, *records).progress()
    assert progress == AnsweredSubagent() and progress.owing() == ()


def test_the_subagent_id_is_named_by_its_transcript():
    assert SubagentId.of_transcript(Path("x/agent-a24a52dcade3de78d.jsonl")).fork == "claude-a24a52dcade3de78d"


def test_a_stalled_fork_row_names_the_fork_its_quiet_minutes_and_its_last_call(tmp_path):
    owed = transcript(tmp_path, PROMPT, CALL).progress()
    fork = RecordedThreadIncarnation("claude-a24a52dcade3de78d", 1792869186.0)
    row = ForkStalled(fork, owed.at, "claude-code", owed.at, owed)
    line = row.line()
    assert line.startswith("STALLED fork claude-a24a52dcade3de78d of claude-code")
    assert "timeout 900 sleep 900" in line and "read its tool calls and send its next step" in line
    assert row.began() == owed.at + ForkStalled.seconds
    later = ForkStalled(fork, owed.at, "claude-code", owed.at + 60, owed)
    assert row.observation_key() == later.observation_key()


TARGET = "238db6176bafb56e3d28297c68eb94a4a33a6b3c"


def finished_install(logs: InstallLogs, tmp_path: Path, target: str, phases: list[PhaseTiming]) -> None:
    unit = logs.minted()
    run = InstallRun(InstallRequest(checkout=tmp_path, to=target, project=tmp_path),
                     logs.root, tmp_path, target)
    unit.request.write_text(json.dumps(FieldCodec.encode(run)))
    upgrade = RehearsedUpgrade("a" * 40, target, logs.root, (), FreshRehearsal(), phases=phases)
    unit.result.write_text(json.dumps(FieldCodec.encode(upgrade)))


def test_the_installed_runs_phases_over_the_healthy_line_are_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(RecordedBuildIdentity, "installed", classmethod(
        lambda cls: cls((RepositoryCommit(CorePackage.repository, TARGET),))))
    logs = InstallLogs(tmp_path / ".bus")
    finished_install(logs, tmp_path, "c" * 40, [PhaseTiming(TreeClosePhase(), 400.0, 400.0)])
    finished_install(logs, tmp_path, TARGET, [PhaseTiming(StopServicesPhase(), 234.0, 234.0),
                                              PhaseTiming(TreeClosePhase(), 59.0, 59.0)])
    comms = type("Comms", (), {"root": logs.root})()
    row, = SlowInstallPhase.violations(comms)
    assert row.phase == StopServicesPhase() and row.seconds == 234.0
    assert row.line().startswith("SLOW install phase StopServicesPhase took 234 s")
    assert row.line().endswith("-> order the fix to that phase's owner")


# --- test_install_logs.py ---

def test_a_new_install_keeps_only_as_many_log_directories_as_backups(tmp_path):
    root = tmp_path / "bus"
    logs = InstallLogs(root)
    older = [tmp_path / f"{logs.prefix}{index}" for index in range(5)]
    for age, path in enumerate(older):
        path.mkdir()
        os.utime(path, (age, age))
    unrelated = tmp_path / ".bus.retired-1"
    unrelated.mkdir()

    minted = logs.minted().logs

    kept = sorted(path for path in tmp_path.iterdir() if path.name.startswith(logs.prefix))
    assert minted in kept
    assert len(kept) == StoreBackup.kept
    assert older[-1] in kept
    assert unrelated.is_dir()


# --- test_install_request_wire.py ---

def test_the_new_installer_reads_the_request_the_installed_runtime_sent():
    """The exact keys core-6cbf66af3 wrote; before this, the first step of the install refused."""
    run = FieldCodec.decode(InstallRun, {
        "command": {
            "project": "/tmp/project", "repos": None, "commander": None, "kind": "install",
            "checkout": "/tmp/checkout", "to": "origin/main", "installer": None, "rehearse": False,
            "selected_inputs": [], "retire": False, "spill_dir": "/tmp/spill",
        },
        "phases": [], "root": "/tmp/root", "scratch": "/tmp/scratch", "target": "a" * 40,
    })
    assert run.command.to == "origin/main"


# --- test_interrupted_rollback.py ---

class RegistryTitleCarry(Carry):
    opened_files = (RegistryFile,)
    def carry(self, *, apply):
        registry = RegistryStore.at(self.root)
        if apply:
            with registry.editing() as edit:
                thread = edit.document.require("worker")
                edit.document.threads[thread.name] = replace(thread, title=GivenThreadText("Carried title"))
                edit.commit()
        return Carried(1, rewritten=tuple(path.relative_to(self.root) for path in registry.written))


KILLED_RESTORE = """
import os, signal, sys
from pathlib import Path
from agent_comms.installer.backup import StoreBackup
from agent_comms.storage.maintenance_barrier import MaintenanceBarrier, MaintenanceOperator
from agent_comms.registry.registry_store import RegistryStore

root, route, path = map(Path, sys.argv[1:4])
registry = RegistryStore.at(root)
publication = registry.written[int(sys.argv[4])]
original_replace = os.replace
def killed_publication(source, target, **directories):
    original_replace(source, target, **directories)
    if Path(target).name == publication.name:
        os.kill(os.getpid(), signal.SIGKILL)
os.replace = killed_publication
hold = MaintenanceBarrier(registry.path).begin(MaintenanceOperator.current())
with hold.holding():
    StoreBackup(root, route, path).restore(lambda: None)
raise AssertionError("The selected registry publication was never restored")
"""


@dataclass(frozen=True)
class CarryingRoot:
    """A private bus with one declared thread, its route and its backup spill: the root an
    install finds after a carry that a backup preceded."""

    tmp_path: Path
    comms: Comms

    @classmethod
    def prepared(cls, tmp_path: Path) -> CarryingRoot:
        comms = prepare_native_comms(wire(tmp_path / "wire"))
        comms.registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
        active_route_path().parent.mkdir(mode=0o700, parents=True)
        return cls(tmp_path, comms)

    @property
    def registry(self) -> RegistryStore:
        return RegistryStore.at(self.comms.root)

    @property
    def spill(self) -> Path:
        return self.tmp_path / "backups"

    def backup(self, written: tuple[Path, ...]) -> StoreBackup:
        return StoreBackup.take(self.comms.root, active_route_path(), written, self.spill)

    def carry(self) -> None:
        RegistryTitleCarry(LiveFilesRequest(self.comms.root), self.spill).carry(apply=True)

    def digests(self) -> dict[Path, str]:
        return {
            resource.live(self.comms.root): resource.owner.digest(resource.live(self.comms.root))
            for resource in InstallationFiles(LiveFilesRequest(self.comms.root)).owned_files(
                self.registry.written)
        }

    def refused_install(self) -> None:
        """Enter the real installer; its next Git command fails on the missing checkout, so
        rollback recovery must finish before a checkout can be inspected or a stack built."""
        with pytest.raises(UpgradeRefused, match="missing-checkout"):
            upgrade(
                InstallRequest(checkout=self.tmp_path / "missing-checkout",
                               mode=RehearsalMode(), spill_dir=self.spill),
                self.comms.root, "HEAD", self.tmp_path / "install-scratch",
                LaunchRuntime.running(), lambda: None, InstallReport(),
            )


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL and private registry require POSIX")
def test_next_install_completes_a_killed_registry_restore(tmp_path, installed_runtime):
    # The temporary installation's HOME selects only this test's route and runtime.
    root = CarryingRoot.prepared(tmp_path)
    backup = root.backup(root.registry.written)
    expected = root.digests()
    root.carry()
    killed = subprocess.run(
        [sys.executable, "-c", KILLED_RESTORE, str(root.comms.root), str(active_route_path()),
         str(backup.path), "0"],
        capture_output=True, text=True, timeout=30,
    )
    assert killed.returncode == -signal.SIGKILL, killed.stdout + killed.stderr
    root.refused_install()
    assert root.digests() == expected
    assert root.comms.registry.require("worker").title != GivenThreadText("Carried title")


def test_next_install_leaves_a_completed_installs_backup_alone(tmp_path, installed_runtime):
    # Install 24: every completed install leaves a backup that differs from the live root
    # it carried. Differing is not a restore that began, so the next install must neither
    # roll the bus back to it nor take the maintenance hold.
    root = CarryingRoot.prepared(tmp_path)
    backup = root.backup(root.registry.written)
    root.carry()
    carried = root.digests()
    assert not backup.original()
    root.refused_install()
    assert root.digests() == carried
    assert root.comms.registry.require("worker").title == GivenThreadText("Carried title")
    assert backup.path.exists()


# --- test_runtime_preparation.py ---

class PreparationEntered(RuntimeError):
    pass


class DeclaredPreparation(RuntimePreparation):
    def prepare(self) -> None:
        raise PreparationEntered("distribution-owned preparation ran")


@pytest.fixture
def preparation_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    metadata = tmp_path / "p928_preparation-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: p928-preparation\nVersion: 1.0\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    return metadata / "entry_points.txt"


def test_target_probe_runs_the_distribution_declaration(preparation_metadata: Path):
    implementation = f"{DeclaredPreparation.__module__}:{DeclaredPreparation.__qualname__}"
    preparation_metadata.write_text(
        f"[{RuntimePreparation.entry_point_group}]\nrequirement = {implementation}\n"
    )
    with pytest.raises(PreparationEntered, match="distribution-owned preparation ran"):
        PreparePackageProbe("p928-preparation").run()


@pytest.mark.parametrize("value", [object(), object, RuntimePreparation])
def test_foreign_preparation_must_be_a_concrete_nominal_class(value: object):
    with pytest.raises(TypeError):
        RuntimePreparation.decode(value)


@pytest.mark.parametrize("entries", ["", "first = builtins:object\nsecond = builtins:object\n"])
def test_declared_preparation_requires_exactly_one_entry_point(
    preparation_metadata: Path, entries: str,
):
    preparation_metadata.write_text(f"[{RuntimePreparation.entry_point_group}]\n{entries}")
    with pytest.raises(ValueError, match="expected one"):
        RuntimePreparation.load("p928-preparation")


def test_entry_point_shape_does_not_admit_an_unrelated_class(preparation_metadata: Path):
    preparation_metadata.write_text(
        f"[{RuntimePreparation.entry_point_group}]\nrequirement = builtins:object\n"
    )
    with pytest.raises(TypeError, match="must implement"):
        RuntimePreparation.load("p928-preparation")


# --- test_runtime_publication.py ---

def test_pointer_publication_does_not_kill_unselected_runtime_processes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    # These tiny process-lifetime runtimes contain no packaged harness commands.
    monkeypatch.setenv("PATH", str(tmp_path / "no-harnesses"))
    runtimes = {name: tmp_path / name for name in ("previous-runtime", "runtime")}
    for runtime in runtimes.values():
        (runtime / "bin").mkdir(parents=True)
        (runtime / "bin/python").symlink_to(sys.executable)
        RuntimeResolution(core_commit="process-lifetime-fixture", packages={}).save(runtime)
    current = LaunchRuntime.current_pointer()
    current.parent.mkdir(parents=True)
    current.symlink_to(runtimes["previous-runtime"])
    retired, kept = (
        subprocess.Popen([runtime / "bin/python", "-c", "import time; time.sleep(60)"])
        for runtime in runtimes.values()
    )
    try:
        RuntimePublication(runtimes["runtime"].resolve(), {}).publish_links()
        assert retired.poll() is None
        assert kept.poll() is None and current.readlink() == runtimes["runtime"].resolve()
        RuntimePublication(runtimes["runtime"].resolve(), {}).publish_links()
        assert retired.poll() is None and kept.poll() is None
        assert current.resolve() == runtimes["runtime"].resolve()
    finally:
        for child in (retired, kept):
            child.kill()
            child.wait()


def test_publication_retires_runtime_links_it_no_longer_declares(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "no-harnesses"))
    runtime = tmp_path / "runtime"
    (runtime / "bin").mkdir(parents=True)
    (runtime / "bin/python").symlink_to(sys.executable)
    (runtime / "bin/agent-comms-team").write_text("")
    RuntimeResolution(core_commit="renamed-script-fixture", packages={}).save(runtime)
    current = LaunchRuntime.current_pointer()
    current.parent.mkdir(parents=True)
    current.symlink_to(runtime)
    published = tmp_path / ".local/bin"
    published.mkdir(parents=True)
    # A console script a previous publication wrote under its old name, and the owner's own link.
    (published / "agent-comms-commander").symlink_to(current / "bin/agent-comms-commander")
    (published / "own-tool").symlink_to("/usr/bin/env")
    declared = published / "agent-comms-team"

    RuntimePublication(runtime.resolve(), {declared: runtime.resolve() / "bin/agent-comms-team"}).publish_links()

    assert sorted(entry.name for entry in published.iterdir()) == ["agent-comms-team", "own-tool"]
    assert declared.readlink() == current / "bin/agent-comms-team"


# --- test_runtime_wire_install.py ---

@pytest.fixture
def outgoing_tree(tmp_path):
    wire = OutgoingWire.at()
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    for entry in wire.imports:
        path = checkout / entry.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((wire.checkout / entry.path).read_text())
    cutover = checkout / "tools/cutover"
    cutover.mkdir(parents=True)
    (cutover / "__init__.py").touch()
    subprocess.run(("git", "init", "-q", str(checkout)), check=True)
    subprocess.run(("git", "-C", str(checkout), "add", "src", "tools"), check=True)
    fixture_git.run(checkout, "commit", "-qm", "outgoing source")
    return wire, checkout


def stamped_child(tmp_path, checkout):
    """Controlled foreign process response; production reads this value from CoreStamp.

    No old library is imported into the target process, and the selected commit need
    not be either HEAD or its parent.
    """
    commit = subprocess.check_output(("git", "-C", str(checkout), "rev-parse", "HEAD"), text=True).strip()
    child = tmp_path / "runtime" / "bin" / "python"
    child.parent.mkdir(parents=True)
    child.write_text(f"#!/bin/sh\nprintf '%s\\n' {shlex.quote(commit)}\n")
    child.chmod(0o700)
    return LaunchRuntime(child)


def test_crosses_runtimes_installed_stamp_refuses_session_drift(outgoing_tree, tmp_path):
    """The installed stamp, not HEAD, selects the outgoing wire: a commit whose PauseSession
    field differs is refused by the check the install runs before maintenance
    (upgrade.py: installed.require_runtime_wire())."""
    wire, checkout = outgoing_tree
    session, = (entry for entry in wire.imports if entry.names == (PauseSession.__name__,))
    path = checkout / session.path
    tree = ast.parse(path.read_text())
    declaration, = (node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name == PauseSession.__name__)
    field, = (node for node in declaration.body if isinstance(node, ast.AnnAssign))
    field.target = ast.Name(id="old_process", ctx=ast.Store())
    path.write_text(ast.unparse(tree))
    fixture_git.run(checkout, "commit", "-qam", "old wire")
    runtime = stamped_child(tmp_path, checkout)
    # HEAD is now compatible. Only the installed stamp still selects the older fields.
    path.write_text((wire.checkout / session.path).read_text())
    fixture_git.run(checkout, "commit", "-qam", "new compatible HEAD")
    with InstallCommands() as commands, pytest.raises(RuntimeWireChanged) as refused:
        Stack(checkout, commands, runtime=runtime).require_runtime_wire()
    assert "PauseSession declares (old_process: ProcessIdentity), sent as (process: ProcessIdentity)" in str(refused.value)


def test_crosses_runtimes_accepts_matching_installed_source(outgoing_tree, tmp_path):
    _, checkout = outgoing_tree
    with InstallCommands() as commands:
        Stack(checkout, commands, runtime=stamped_child(tmp_path, checkout)).require_runtime_wire()
    assert not tuple(tmp_path.glob("runtime-wire-*"))


# --- test_writer_owned_stores.py ---

BARE_TARGET = '{"name":"#comms"}'


@pytest.fixture
def writer_owned_store(tmp_path):
    class SavedTabTables(SharedFileTables, DurableTables):
        """The saved view's declaration, not a second schema in the test."""

    @dataclass(frozen=True)
    class SavedTab(SavedTabTables, TypedTable):
        target: Annotated[CommandTarget, Column(primary_key=True)]
        position: int

    stored = tmp_path / "state" / "saved.db"
    stored.parent.mkdir()

    class SavedViewStore(WriterOwnedStore):
        @classmethod
        def path(cls) -> Path:
            return stored

        @classmethod
        def table_schema(cls) -> type[TableSchema]:
            return SavedTabTables

    with closing(SQLiteFile.writer(stored)) as db, db:
        SavedTabTables.install_schema(db, WriterOwnedFile())
    try:
        yield SavedViewStore, SavedTab
    finally:
        stored.unlink(missing_ok=True)


def test_writer_owned_carry_refuses_an_undecodable_target_with_its_rowid(
    writer_owned_store, tmp_path,
):
    store, row = writer_owned_store
    with closing(SQLiteFile.writer(store.path())) as db, db:
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute(f'INSERT INTO "{row.declared_name}" VALUES (?, ?)', (BARE_TARGET, 0))
    original = store.path().read_bytes()
    with pytest.raises(RelationViolationError) as refused:
        store.practice_opening(LiveFilesRequest(tmp_path), tmp_path)
    text = str(refused.value)
    assert str(store.path()) in text
    assert f"{row.declared_name} rowid 1 cannot decode" in text
    assert "kind" in text
    assert store.path().read_bytes() == original


def test_writer_owned_carry_opens_valid_targets_without_writing_the_source(
    writer_owned_store, tmp_path,
):
    store, row = writer_owned_store
    with closing(SQLiteFile.writer(store.path())) as db, db:
        row(ChannelTarget("#comms"), 0).insert(db)
    original = store.path().read_bytes()
    store.practice_opening(LiveFilesRequest(tmp_path), tmp_path)
    assert store.path().read_bytes() == original


def test_writer_owned_carry_validates_without_rowid_tables(tmp_path):
    class KeyedTables(SharedFileTables, DurableTables):
        """A writer can own keyed tables as well as SQLite-numbered ones."""

    @dataclass(frozen=True)
    class SavedKey(KeyedTables, WithoutRowid, declared_name="saved_keys"):
        key: Annotated[str, Column(primary_key=True)]
        target: CommandTarget

    stored = tmp_path / "keyed.db"

    class KeyedStore(WriterOwnedStore):
        @classmethod
        def path(cls) -> Path:
            return stored

        @classmethod
        def table_schema(cls) -> type[TableSchema]:
            return KeyedTables

    with closing(SQLiteFile.writer(stored)) as db, db:
        KeyedTables.install_schema(db, WriterOwnedFile())
        SavedKey("first", ChannelTarget("#comms")).insert(db)
    directory = tmp_path / "copy"
    directory.mkdir()
    try:
        KeyedStore.practice_opening(LiveFilesRequest(directory), directory)
    finally:
        stored.unlink(missing_ok=True)


@pytest.fixture
def writer_owned_step(writer_owned_store):
    store, row = writer_owned_store

    class SavedViewCarry(Carry):
        opened_files: ClassVar[tuple[type[RootFile], ...]] = ()
        writer_owned = (store,)

        def carry(self, *, apply: bool) -> Carried:
            changed = 0
            rewritten = []
            for resource in store.resources(self.files):
                path = self.files.location(resource)
                self.require_confined(path)
                with closing(store.read_snapshot(path)) as db:
                    (count,) = db.execute(
                        f'SELECT count(*) FROM "{row.declared_name}" WHERE target = ?', (BARE_TARGET,),
                    ).fetchone()
                changed += count
                if apply and count:
                    (column,) = row._fields_named(("target",))
                    with closing(store.writer(path)) as db, db:
                        self.rewrite_stored(db, row, FieldCodec.field_plan(row, column.name), [
                            (column.encode(ChannelTarget("#comms")), BARE_TARGET),
                        ])
                    rewritten.append(resource.path)
            return Carried(changed, rewritten=tuple(rewritten))

    return SavedViewCarry


def test_writer_owned_carry_copies_migrates_and_restores_original_bytes(
    writer_owned_store, writer_owned_step, tmp_path,
):
    store, row = writer_owned_store
    with closing(SQLiteFile.writer(store.path())) as db, db:
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute(f'INSERT INTO "{row.declared_name}" VALUES (?, ?)', (BARE_TARGET, 0))
    original = store.path().read_bytes()
    root = tmp_path / "bus"
    root.mkdir()
    step = writer_owned_step(LiveFilesRequest(root), tmp_path / "spill")
    assert step.input_files() == (store.path(),)
    assert step.carry(apply=False).changed == 1
    name = store.retained_filename()
    backup = StoreBackup.take(root, tmp_path / "route", step.input_files(), tmp_path / "backup")
    assert tuple(path for path in backup.selected_files()
                 if path.is_relative_to(store.retained_directory)) == (name,)
    assert Carried(1, rewritten=(store.path(),)).for_step(step).rewritten == (name,)
    assert Carried(1, rewritten=(name,)).for_step(step).rewritten == (name,)

    copy = PracticeCopy(root, tmp_path / "practice")
    copy.include(step.input_files())
    copied_step = replace(step, files=copy.request)
    copied_paths = tuple(copied_step.files.location(resource)
                         for resource in store.resources(copied_step.files))
    assert Carried(1, rewritten=copied_paths).for_step(copied_step).rewritten == (name,)
    with pytest.raises(RelationViolationError):
        copied_step.require_confined(store.path())
    assert copied_step.carry(apply=True).rewritten == (name,)
    assert WriterOwnedOpeningProbe(
        copy.request, (store,), scratch=tmp_path / "scratch").run() == copied_paths
    for copied_path in copied_paths:
        with closing(store.read_snapshot(copied_path)) as db:
            assert row.select(db)[0].target == ChannelTarget("#comms")
    assert store.path().read_bytes() == original

    assert step.carry(apply=True).changed == 1
    assert not backup.stores_original()
    backup.restore(lambda: None)
    assert backup.stores_original()
    assert store.path().read_bytes() == original


def test_writer_owned_carry_refuses_an_undeclared_external_file(
    writer_owned_step, tmp_path,
):
    root = tmp_path / "bus"
    root.mkdir()
    step = writer_owned_step(LiveFilesRequest(root), tmp_path / "spill")
    outside = tmp_path / "unrelated.db"
    outside.touch()
    with pytest.raises(RelationViolationError):
        step.require_confined(outside)
    with pytest.raises(RelationViolationError):
        StoreBackup.take(root, tmp_path / "route", (outside,), tmp_path / "backup")
    alias = root / "alias"
    alias.symlink_to(outside)
    with pytest.raises(RelationViolationError):
        step.require_confined(alias)


def test_writer_owned_carry_preserves_its_declaration_across_cli_and_worker_boundaries(
    writer_owned_store, tmp_path,
):
    store, row = writer_owned_store
    parser = build_parser()
    command = PlannedReconcileCliCommand.from_arguments(parser.parse_args([
        "planned-reconcile", "--carrying", store.declared_name,
    ]))
    assert command.carrying == (store,)
    empty = PlannedReconcileCliCommand.from_arguments(parser.parse_args([
        "planned-reconcile", "--carrying",
    ]))
    assert empty.carrying == ()
    probe = WriterOwnedOpeningProbe(
        LiveFilesRequest(tmp_path), (store,), scratch=tmp_path / "scratch")
    decoded = FieldCodec.decode(WriterOwnedOpeningProbe, FieldCodec.encode(probe))
    assert decoded == probe
    assert decoded.run() == (store.path(),)
    copied_root = tmp_path / "copied"
    copied_probe = WriterOwnedOpeningProbe(
        RetainedCopyRequest(copied_root, tmp_path), (store,), scratch=tmp_path / "scratch")
    copied_decoded = FieldCodec.decode(WriterOwnedOpeningProbe, FieldCodec.encode(copied_probe))
    assert copied_decoded.stores == (store,)
    assert copied_decoded.files.root == copied_root
    assert copied_decoded.files.source_root() == tmp_path
    assert copied_decoded == copied_probe


def test_writer_owned_backup_preserves_primary_and_committed_wal_bytes(
    writer_owned_store, writer_owned_step, tmp_path,
):
    store, row = writer_owned_store
    root = tmp_path / "bus"
    root.mkdir()
    step = writer_owned_step(LiveFilesRequest(root), tmp_path / "spill")
    wal = SQLiteFile.wal_path(store.path())
    with closing(SQLiteFile.writer(store.path())) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute(f'INSERT INTO "{row.declared_name}" VALUES (?, ?)', (BARE_TARGET, 0))
        db.commit()
        original = store.path().read_bytes()
        committed_wal = wal.read_bytes()
        backup = StoreBackup.take(root, tmp_path / "route", step.input_files(), tmp_path / "backup")
        assert store.path().read_bytes() == original
        assert wal.read_bytes() == committed_wal
    # The writer is closed before any replacement: a bus hold alone does not stop it.
    assert step.carry(apply=True).changed == 1
    backup.restore(lambda: None)
    assert backup.stores_original()
    assert store.path().read_bytes() == original
    assert wal.read_bytes() == committed_wal
    with closing(SQLiteFile.read_snapshot(store.path())) as db:
        assert db.execute(f'SELECT target FROM "{row.declared_name}"').fetchall()[0][0] == BARE_TARGET


