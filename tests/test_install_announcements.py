"""Typed installer results use the real publisher and retained channel history."""
import sys
from io import StringIO
from pathlib import Path

import pytest
from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.cli_bridges.bridge_pause import UnobservedBridge
from agent_comms.cli_support.cli_runtime import build_parser
from agent_comms.cli_verbs.history import HistoryCliCommand
from agent_comms.cli_verbs.read_back import BusReadBack
from agent_comms.cli_verbs.reconcile_stores import StoreDifference
from agent_comms.errors import RelationViolationError, ThreadNotStoppedError
from agent_comms.execution.launch_runtime import LaunchRuntime, RestoredRuntime
from agent_comms.execution.root_runtime import RootRuntimeStore
from agent_comms.host_services import RestartedService
from agent_comms.installer.backup import BackupReport, RestoreSpace
from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.install_choices import LiveMode, RehearsalMode
from agent_comms.installer.install_report import InstallReport
from agent_comms.installer.interpreter_operation import CommandPhase, InstalledProgram, PhaseTiming
from agent_comms.installer.owner_starts import RefusedOwner, StartedOwner
from agent_comms.installer.probes.carry import Carried
from agent_comms.installer.probes.harnesses import InstallResult
from agent_comms.installer.probes.report import InstallReportProbe
from agent_comms.installer.refusals import InstallRolledBack, InterpreterWorkerDied, UpgradeRefused
from agent_comms.installer.reporting import (
    UnattemptedPublication,
    UnconfirmedPublication,
    UnpostedWriter,
)
from agent_comms.installer.request import InstallRequest
from agent_comms.installer.target_tree import TargetTree
from agent_comms.installer.upgrade import upgrade
from agent_comms.installer.upgrade_phases import RuntimeWriter, Stack
from agent_comms.installer.upgrade_records import (
    CarriedPass,
    CarriedRun,
    CreatedRun,
    FinishedInstall,
    FreshRehearsal,
    InstalledUpgrade,
    RehearsalFiles,
    RetiredRun,
    StepRun,
    UnchangedRun,
    UnresumedUpgrade,
    Upgrade,
)
from agent_comms.messaging.channel_targets import CommsTag
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.registry.registry_document import NoTeamProject
from agent_comms.registry.thread_identity import (
    ServiceThreadRole,
    UserThreadRole,
)
from agent_comms.registry.threads import ExternalThread, NativeThread, ServiceThread
from agent_comms.storage.typed_table import SQLiteSchemaDifference
from cli_command import core
from conftest import declare_test_bus
from source_revision_fixture import SourceRepository

RESTARTED = RestartedService("Connector on port 1 for /bus", Path("/runtime/bin/python"))


@pytest.mark.parametrize("flags, mode, serialized", (
    ((), LiveMode, False), (("--rehearse",), RehearsalMode, True),
))
def test_install_mode_decodes_the_launchers_single_boolean_wire_form(flags, mode, serialized):
    arguments = build_parser().parse_args(("install", *flags))
    command = arguments.command_declaration.from_arguments(arguments)
    assert type(command.mode) is mode
    encoded = FieldCodec.encode(command)
    assert encoded["rehearse"] is serialized and "mode" not in encoded
    assert FieldCodec.decode(type(command), encoded) == command


def test_failed_rehearsal_does_not_publish_to_the_source_bus(private_comms, tmp_path):
    source = SourceRepository.create(tmp_path / "source")
    target = source.git(source.checkout, "rev-parse", "HEAD").strip()
    (source.checkout / "owner.py").write_text("# Tracked local change refuses the rehearsal.\n")
    before_bus = private_comms.bus.bus.revision()
    before_registry = private_comms.registry.snapshot()

    with pytest.raises(UpgradeRefused, match="local changes"):
        upgrade(
            InstallRequest(checkout=source.checkout, mode=RehearsalMode(),
                           spill_dir=tmp_path / "spill"),
            private_comms.root, target, tmp_path / "scratch",
            LaunchRuntime.running(),
            lambda stack: pytest.fail("A refused rehearsal cannot install harnesses"),
            InstallReport(),
        )

    assert private_comms.bus.bus.revision() == before_bus
    assert private_comms.registry.snapshot() == before_registry


@pytest.mark.parametrize("live", (
    CarriedRun(
        steps=(StepRun("carry_order_scopes", Carried(6)),),
        files=RehearsalFiles(3, 1, (Path("todos.sqlite3"),), 1024),
        read=BusReadBack(2), stopped=("worker",), services=(RESTARTED,),
        started=(StartedOwner("worker"), RefusedOwner("busy", "already running")),
        restore_space=RestoreSpace(1024, 4096),
        backup=BackupReport("saved-before-install", 1024), retired_backups=(),
    ),
    UnchangedRun(),
    CreatedRun((RESTARTED,), "created route"),
    RetiredRun(services=(RESTARTED,), route="created route", stopped=("worker",),
               retired=Path("retired-bus")),
), ids=("carried", "unchanged", "created", "retired"))
def test_typed_results_publish_as_installer_and_survive_history_read(private_comms, live):
    comms = declare_test_bus(private_comms, channels=("comms",))
    found = Upgrade("a" * 40, "b" * 40, comms.root, ("carry_order_scopes",))
    installed = InstalledUpgrade(
        found.source, found.target, found.root, found.pending, FreshRehearsal(),
        live, InstallResult(NoTeamProject(), {}),
        phases=[PhaseTiming(CommandPhase(("uv", "sync")), 61.2, 61.2),
                *(PhaseTiming(CommandPhase(("git", "show", str(index))), 0.1, 0.2)
                  for index in range(7))],
    )
    # The wire codec still carries the same result family and fields after factoring.
    decoded = FieldCodec.decode(Upgrade, FieldCodec.encode(installed))
    assert decoded == installed
    InstallReportProbe(comms.root, "\n".join(("Install starting", *found.lines()))).run()
    InstallReportProbe(comms.root, "\n".join(FinishedInstall(decoded).lines())).run()
    messages = tuple(reversed(HistoryCliCommand(target="#comms").apply(comms).messages))
    assert len(messages) == 2
    assert tuple(message.sender for message in messages) == ("installer", "installer")
    assert all(found.target[:12] in message.body for message in messages)
    assert all(line in messages[1].body for line in live.lines())
    assert installed.phases[0].line() in messages[1].body
    diagnostics = StringIO()
    decoded.write_phases(diagnostics)
    assert diagnostics.getvalue().splitlines()[1:] == [timed.line() for timed in installed.phases]
    assert installed.phases[-1].line() not in messages[1].body
    sender = comms.registry.require("installer")
    assert type(sender) is ServiceThread
    assert sender.role is ServiceThreadRole


def test_rollback_and_refusal_are_published_from_their_error_types(private_comms):
    comms = declare_test_bus(private_comms, channels=("comms",))
    error = UpgradeRefused("carry_order_scopes refused its rows")
    runtime = LaunchRuntime(Path("/saved-original-runtime/bin/python"))
    restored = InstallRolledBack(error, "saved-original-bus", runtime=runtime)
    InstallReportProbe(comms.root, "\n".join(error.lines())).run()
    InstallReportProbe(comms.root, "\n".join(restored.lines())).run()
    messages = tuple(reversed(HistoryCliCommand(target="#comms").apply(comms).messages))
    assert len(messages) == 2
    assert all(message.sender == "installer" for message in messages)
    assert all(line in messages[1].body for line in restored.lines())
    assert str(error) in messages[1].body
    assert str(runtime.prefix) in messages[1].body
    completed = core("--root", str(comms.root), "history", "#comms")
    assert completed.returncode == 0, completed.stderr
    assert FieldCodec.parse(completed.stdout) == HistoryCliCommand(target="#comms").apply(comms).to_wire()


def test_a_fresh_bus_carries_the_installer_report_into_its_declared_channel(private_comms):
    # No thread carries the comms tag and nobody created it: CommsTag declares the channel.
    probe = InstallReportProbe(private_comms.root, "\n".join(
        UpgradeRefused("stopped before carrying").lines()))
    probe.run()
    history = HistoryCliCommand(target=CommsTag.channel()).apply(private_comms).messages
    assert len(history) == 1 and history[0].body == probe.body
    original = private_comms.registry.require("installer")
    probe.register(private_comms.registry)
    assert private_comms.registry.require("installer").incarnation == original.incarnation


def test_archived_installer_is_redeclared_as_a_publisher_not_a_colleague(private_comms):
    comms = declare_test_bus(private_comms, channels=("comms",))
    original = comms.registry.declare(ExternalThread(
        "installer", frozenset(), Checkout(comms.root)))
    comms.threads.archive(original.name)
    before = comms.bus.bus.revision()
    with pytest.raises(RelationViolationError):
        comms.messaging.send(original.name, CommsTag.channel(), "Archived legacy publisher")
    assert comms.bus.bus.revision() == before

    probe = InstallReportProbe(comms.root, "Service publication after archival")
    probe.run()
    sender = comms.registry.require(original.name)
    assert sender.incarnation == original.incarnation
    assert sender.role is ServiceThreadRole
    assert type(sender) is ServiceThread
    assert sender.role.executor(sender) == ()
    assert sender.channel_recipients() == ()
    assert original.name not in {thread.name for thread in comms.registry.snapshot().channel_audience()}
    comms.registry.status(original.name).require_publication()
    with pytest.raises(RelationViolationError):
        comms.registry.status(original.name).require_visible()
    with pytest.raises(ThreadNotStoppedError):
        comms.threads.archive(original.name)

    writer = comms.registry.declare(NativeThread("writer", frozenset(), Checkout(comms.root)))
    before = comms.bus.bus.revision()
    with pytest.raises(RelationViolationError):
        comms.messaging.send(original.name, CommsTag.channel(), "Wrong agent origin")
    with pytest.raises(RelationViolationError):
        comms.messaging.send(writer.name, CommsTag.channel(), "Wrong service origin", origin=probe.origin)
    with pytest.raises(RelationViolationError):
        comms.messaging.send(writer.name, original.name, "A service is not an inbox")
    assert comms.bus.bus.revision() == before
    probe.run()
    messages = HistoryCliCommand(target=CommsTag.channel()).apply(comms).messages
    assert len(messages) == 2
    assert all(message.body == probe.body for message in messages)
    assert comms.registry.require(original.name).incarnation == original.incarnation


def test_service_registration_does_not_replace_a_human_participant(private_comms):
    comms = declare_test_bus(private_comms, channels=("comms",))
    original = comms.registry.declare(NativeThread(
        "installer", frozenset(), Checkout(comms.root), role=UserThreadRole))
    before = comms.bus.bus.revision()
    with pytest.raises(RelationViolationError):
        InstallReportProbe(comms.root, "Not a service-owned identity").run()
    assert comms.registry.require(original.name) == original
    assert comms.bus.bus.revision() == before


def test_unconfirmed_announcement_keeps_the_worker_failure_not_runtime_authority(
        private_comms, monkeypatch, capsys):
    comms = declare_test_bus(private_comms, channels=("comms",))
    original = comms.registry.declare(NativeThread(
        "installer", frozenset(), Checkout(comms.root), role=UserThreadRole))
    before = RootRuntimeStore.at(comms.root).read()
    revision = comms.bus.bus.revision()
    repository = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PYTHONPATH", str(repository / "src"))
    with InstallCommands() as commands:
        stack = Stack(repository, commands, runtime=RestoredRuntime(Path(sys.executable)))
        writer = RuntimeWriter(comms.root, stack)
        report = InstallReport()
        report.starting(writer, "b" * 40)
        publication = report.announcement
        assert type(publication) is UnconfirmedPublication
        assert type(publication.failure) is InterpreterWorkerDied
        assert publication.failure.errors
        assert publication.lines()[0] in capsys.readouterr().err
        assert report.writer is writer
    assert RootRuntimeStore.at(comms.root).read() == before
    assert comms.registry.require(original.name) == original
    assert comms.bus.bus.revision() == revision


def test_rehearsal_announcement_has_no_publication_attempt():
    writer = RehearsalMode().destination(UnpostedWriter())
    report = InstallReport()
    report.starting(writer, "b" * 40)
    assert type(report.announcement) is UnattemptedPublication
    assert report.announcement.lines() == ()
    assert report.writer is writer


def test_a_read_back_that_differs_from_before_the_carry_refuses():
    passed = CarriedPass(steps=(), files=RehearsalFiles.none(), read=BusReadBack(2))
    passed.require_read(BusReadBack(2))
    with pytest.raises(UpgradeRefused, match="before its carry it read"):
        passed.require_read(BusReadBack(3))


def test_an_install_whose_bridges_did_not_resume_says_so_in_its_headline(private_comms):
    comms = declare_test_bus(private_comms, channels=("comms",))
    unresumed = UnresumedUpgrade(
        "a" * 40, "b" * 40, comms.root, (), FreshRehearsal(), UnchangedRun(),
        InstallResult(NoTeamProject(), {}), phases=[],
        bridge_resumes=(UnobservedBridge("copied-session", "new runtime absent"),),
    )
    InstallReportProbe(comms.root, "\n".join(FinishedInstall(unresumed).lines())).run()
    body = HistoryCliCommand(target=CommsTag.channel()).apply(comms).messages[0].body
    assert body.startswith(UnresumedUpgrade.finished)
    assert all(line in body for line in unresumed.bridge_resumes[0].lines())


@pytest.mark.parametrize("failure", ("none", "work", "cleanup"))
def test_terminal_report_follows_real_tree_cleanup_and_keeps_original_error(
        private_comms, tmp_path, failure, monkeypatch):
    comms = declare_test_bus(private_comms, channels=("comms",))
    source = SourceRepository.create(tmp_path / "source")
    target = source.main_commit
    tree = TargetTree(tmp_path / "scratch", target, repo=source.checkout)
    tree.add()
    # This source test selects its source interpreter explicitly. The installed journey
    # separately qualifies artifact-only imports and the predecessor runtime.
    repository = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PYTHONPATH", str(repository / "src"))
    with InstallCommands() as commands:
        stack = Stack(repository, commands,
                      runtime=RestoredRuntime(Path(sys.executable)))
        writer = RuntimeWriter(comms.root, stack)
        report = InstallReport()
        refusal = UpgradeRefused("operation refused before its result")
        installed = InstalledUpgrade(
            "a" * 40, target, comms.root, (), FreshRehearsal(), UnchangedRun(),
            InstallResult(NoTeamProject(), {}), phases=[],
        )
        observed = None
        try:
            with report.running(tree, commands.clock):
                report.starting(writer, target)
                if failure == "work":
                    raise refusal
                if failure == "cleanup":
                    source.git(source.checkout, "worktree", "lock", str(tree.path))
                published = stack.extended(Stack, program=InstalledProgram())
                report.writer = RuntimeWriter(comms.root, published)
                report.complete(installed)
        except (UpgradeRefused, GitCommandError) as error:
            observed = error
        finally:
            if tree.path.exists():
                source.git(source.checkout, "worktree", "unlock", str(tree.path))
                tree.__exit__()
    messages = tuple(reversed(HistoryCliCommand(target=CommsTag.channel()).apply(comms).messages))
    assert len(messages) == 2 and messages[0].body.startswith("Install starting")
    assert not tree.scratch.exists()
    if failure == "none":
        assert observed is None
        assert messages[1].body.startswith("Install finished")
    else:
        assert observed is not None
        assert messages[1].body.startswith("Install failed")
        assert "Install finished" not in messages[1].body
        if failure == "work":
            assert observed is refusal
        else:
            assert isinstance(observed, GitCommandError)


def test_a_reported_reconcile_keeps_the_schema_objects_it_rebuilt():
    """A report holds its steps as StepRun and crosses the worker as that declared type, so
    what reconcile-stores rebuilt each store for must live on StepRun itself."""
    difference = StoreDifference(Path("bus.sqlite3"), SQLiteSchemaDifference("messages", "old", "new"))
    step = StepRun("reconcile-stores", Carried(1, rewritten=(Path("bus.sqlite3"),)), (difference,))
    carried = CarriedPass((step,), RehearsalFiles(6, 1, (Path("bus.sqlite3"),), 1024), BusReadBack(1))
    assert FieldCodec.decode(CarriedPass, FieldCodec.encode(carried)).steps == (step,)
    assert "  bus.sqlite3: messages: stored old; declared new" in step.lines()
