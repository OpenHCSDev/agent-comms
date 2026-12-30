from agent_comms.cli_verbs.sync_test_environment import TestEnvironmentDependencies
"""Consolidated projects behavioral regression suite (16 modules, 53 tests)."""

from pathlib import Path
import pytest
from agent_comms.comms import Comms
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.thread_status import ArchivedThreadStatus
from agent_comms.registry.threads import NativeThread
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.task_attachments.owner_notices import OrderNotice
from agent_comms.team.standing_rules import BranchBehindMain
from conftest import declare_test_bus
from dataclasses import replace
from agent_comms.cli_support.cli_runtime import build_parser
from agent_comms.cli_verbs.publish_checkout import PublishCheckoutCliCommand
from agent_comms.cli_verbs.sync_checkout import SyncCheckoutCliCommand
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.projects.checkout_publication import PublishingCheckout
from agent_comms.projects.checkouts import (
    Checkout,
    NewBranchStart,
)
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.storage_projection import StorageProjection
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_declaration import StorageDenied
from source_revision_fixture import SourceRepository
from agent_comms.projects.shell_effects import (
    ForbiddenStorageEffect,
    WriteStorageEffect,
    shell_storage_effects,
)
from agent_comms.projects.commit_graph import CheckoutHistory
import subprocess
from agent_comms.installer.native_build_inputs import (
    CloneShape,
    FullClone,
    GitLaunch,
    GitVersion,
    GitVersionUnsupported,
    PartialClone,
)
from agent_comms.projects.repo import Repo
from agent_comms.projects.git_errors import (
    GitCommandError,
    UnavailableCommitError,
)
from test_order_progress import git
import asyncio
from contextlib import AsyncExitStack
from agent_comms.transport.native_tool_transport import AcpUpdateSink
from delivery_owner_fixture import canonical_agent, reply_turn_finished
from native_backend_fixture import native_backend_fixture
from agent_comms.messaging.read_basis import NamedViewer
from test_read_ledger import prepared
from agent_comms.projects.change_report import FileLine
from agent_comms.projects.slop import DeclarationDerivation
from agent_comms.registry.registry_document import NoTeamProject
import json
import os
import sys
from agent_comms.cli_verbs.sync_test_environment import SyncTestEnvironmentCliCommand
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.registry.registry_document import RegisteredTeamProject
from agent_comms.transport.tool_caller import PeerCaller
from agent_comms.execution.launch_runtime import LaunchRuntime
from agent_comms.execution.test_lease import InheritedTestRun, LeaseStart
from agent_comms.installer.commands import InstallCommands
from agent_comms.projects.repository_environment import RepositoryEnvironment
from agent_comms.cli_verbs.sync_test_environment import DeclaredTestEnvironment
import re
from unittest.mock import Mock, patch
import fixture_git
from agent_comms.projects.commit_graph import (
    CheckoutHistory,
    CommitMessages,
    GitCommit,
    GitHistoryCache,
    GitHistorySnapshot,
)
from agent_comms.projects.git_history import (
    CommitsNaming,
    RepositoryReads,
)
from concurrent.futures import ThreadPoolExecutor
from agent_comms.comms import wire
from agent_comms.execution.session_file import RegistrySessionLocation
from agent_comms.projects.shell_effects import AllocateStorageEffect
from agent_comms.transport.owner_connection import socket_path
from agent_comms.transport.tool_caller import NoThreadCaller
from agent_comms.transport.tool_invocation import invoke_tool
import shutil
import sqlite3
from agent_comms.execution.process_platform import ProcessIdentity
from agent_comms.nominal.field_codec import RoomTicket
from agent_comms.projects.shell_effects import shell_storage_effects
from agent_comms.registry.activity import ActivityState
from agent_comms.registry.thread_status import RunningThreadStatus
from agent_comms.storage.storage_room import (
    BuildRoomWork,
    RoomClaim,
    RoomNeed,
    TestGateRoomWork,
    UnitStartRoomWork,
    WaitingRoomPhase,
    WorkPeak,
)
from agent_comms.planning.order_checks import OrderCheck


# --- test_branch_sync_notice.py ---

@pytest.fixture
def branch_notice(comms: Comms, tmp_path: Path) -> tuple[Comms, BranchBehindMain]:
    declare_test_bus(comms, channels=("comms",), threads=(
        NativeThread("colleague", frozenset({"comms"}), Checkout(tmp_path / "colleague")),
        NativeThread("worker", frozenset({"comms"}), Checkout(tmp_path / "worker")),
    ))
    return comms, BranchBehindMain(
        problem="P1", holder=comms.registry.require("worker").incarnation,
        repository=RepositoryName.from_wire("OpenHCSDev/agent-comms"),
        branch="feature/repair", behind=2,
    )


@pytest.mark.parametrize("rename_from,rename_to,target", (
    ("", "", "worker"),
    ("worker", "renamed-worker", "renamed-worker"),
    ("colleague", "renamed-colleague", "worker"),
))
def test_branch_notice_reaches_its_current_holder_in_cores_voice(
    branch_notice: tuple[Comms, BranchBehindMain], rename_from: str, rename_to: str, target: str,
) -> None:
    """No teammate signs Core's rebase reminder: it is an order notice to the holder's current
    name, whoever else is renamed."""
    comms, notice = branch_notice
    if rename_from:
        comms.registry.rename(rename_from, rename_to)
    before = comms.bus.bus.revision()

    notice.enforce(comms)

    assert comms.bus.bus.revision() == before + 1
    message = comms.bus.bus.delivery(before + 1).message
    assert message.target == target
    assert isinstance(message.task, OrderNotice)
    assert notice.branch in message.body
    assert "Rebase your branch onto origin/main" in message.body


@pytest.mark.parametrize("replacement", (False, True))
def test_branch_notice_never_addresses_a_departed_holders_replacement(
    branch_notice: tuple[Comms, BranchBehindMain], replacement: bool,
) -> None:
    comms, notice = branch_notice
    old = comms.registry.require("worker")
    comms.registry.unregister("worker")
    comms.registry.remove("worker")
    if replacement:
        comms.registry.declare(NativeThread(
            "worker", old.tags, old.worktree, created_at=old.created_at + 1))
    before = comms.bus.bus.revision()

    notice.enforce(comms)

    assert comms.bus.bus.revision() == before


def test_branch_notice_skips_an_archived_holder(branch_notice: tuple[Comms, BranchBehindMain]) -> None:
    """2026-11-02 15:04: this reminder to an archived holder raised 'Initial direct target must
    be visible' and failed every heartbeat pass, so no teammate had a board."""

    comms, notice = branch_notice
    comms.registry.register(comms.registry.require("worker"), ArchivedThreadStatus())
    before = comms.bus.bus.revision()

    notice.enforce(comms)

    assert comms.bus.bus.revision() == before


# --- test_checkout_publication.py ---

def test_canonical_sync_and_publication_preserve_source_and_prior_release(private_comms, tmp_path):
    comms = private_comms
    comms.registry.storage_rule = StorageRule(
        volume=tmp_path, floor_gib=0, checkout_base=tmp_path / "checkouts",
        scratch_base=tmp_path / "scratch",
    )
    repository = SourceRepository.create(tmp_path / "git", baseline_files={Path(".gitignore"): "release/\ncurrent\nliteral*\n"})
    checkout = PublishingCheckout(repository.checkout)
    user_file = checkout.path / "user-note"
    user_file.write_text("keep me")
    user_file.chmod(0o640)
    old = checkout.path / "release/old"
    old.mkdir(parents=True)
    (old / "report").write_text("previous")
    (checkout.path / "current").symlink_to("release/old")
    editing = Checkout.add(checkout.path, tmp_path / "editing", NewBranchStart("editing", "main"))
    editing_head = repository.git(editing.path, "rev-parse", "HEAD").strip()
    worker = comms.registry.declare(NativeThread("publisher", frozenset(), editing))
    caller = ThreadCaller(worker.name)
    rule = comms.registry.storage_rule
    with pytest.raises(StorageDenied):
        StorageProjection(rule, worker, comms).require_write(checkout.path / "owner.py")
    # A real upstream descendant is pulled, rather than locally manufacturing a ref.
    repository.git(checkout.path, "switch", "feature")
    (checkout.path / "literal[0]").symlink_to("release/old")
    repository.git(checkout.path, "add", "--force", "--", "literal[0]")
    repository.git(checkout.path, "commit", "-m", "Track a literal symlink before ignoring its namespace")
    repository.git(checkout.path, "switch", "main")
    repository.git(checkout.path, "push", "origin", "feature:main")
    options = build_parser().parse_args([
        "sync-checkout", "--from", worker.name, "--checkout", str(checkout.path),
    ])
    sync = options.command_declaration.from_arguments(options)
    assert sync == SyncCheckoutCliCommand(caller=caller, checkout=checkout)
    with pytest.raises(ValueError, match="default branch"):
        replace(sync, checkout=PublishingCheckout(editing.path)).apply(comms)
    other = SourceRepository.create(tmp_path / "other", RepositoryName.from_wire("example/other"))
    with pytest.raises(ValueError, match="selected project's repository"):
        replace(sync, checkout=PublishingCheckout(other.checkout)).apply(comms)
    alias = tmp_path / "alias"
    alias.symlink_to(checkout.path, target_is_directory=True)
    with pytest.raises(ValueError, match="physical path"):
        replace(sync, checkout=PublishingCheckout(alias)).apply(comms)
    synchronized = sync.apply(comms)
    assert synchronized.receipt.after.head == repository.git(checkout.path, "rev-parse", "origin/main").strip()
    source = rule.roots_of(worker).scratch / "staged"
    source.mkdir(parents=True)
    (source / "report").write_text("accepted report")
    (source / "report").chmod(0o640)
    command = PublishCheckoutCliCommand(caller=caller, checkout=checkout, source=source,
        destination=Path("release/new"), link=Path("current"), previous=Path("release/old"),
        head=synchronized.receipt.after.head)
    published = command.apply(comms)
    assert published.files == 1
    assert (checkout.path / "current/report").read_text() == "accepted report"
    assert (checkout.path / "current/report").stat().st_mode == (source / "report").stat().st_mode
    assert (old / "report").read_text() == "previous"
    assert user_file.read_text() == "keep me" and user_file.stat().st_mode & 0o777 == 0o640
    assert comms.registry.require(worker.name).worktree == editing
    assert repository.git(editing.path, "rev-parse", "HEAD").strip() == editing_head
    with pytest.raises(FileExistsError):
        command.apply(comms)
    with pytest.raises(ValueError, match="link changed"):
        replace(command, destination=Path("release/another")).apply(comms)
    assert not (checkout.path / "release/another").exists()
    for destination in (Path("owner.py"), Path("user-note"), Path("../escape"), Path(".git/objects/new")):
        with pytest.raises(ValueError):
            replace(command, destination=destination, previous=Path("release/new")).apply(comms)
    with pytest.raises(ValueError, match="Stage"):
        replace(command, source=old).apply(comms)
    with pytest.raises(ValueError, match="tracked source"):
        replace(command, destination=Path("release/literal"), link=Path("literal[0]")).apply(comms)
    assert (checkout.path / "literal[0]").readlink() == Path("release/old")
    # A linked source cannot turn a read-only native/scientific original into a bundle.
    (source / "external").symlink_to(user_file)
    with pytest.raises(ValueError, match="regular files"):
        replace(command, destination=Path("release/linked"), previous=Path("release/new")).apply(comms)
    assert not (checkout.path / "release/linked").exists()
    # Unrelated tracked edits survive ordinary fast-forward; locally-ahead commits are refused.
    (checkout.path / "owner.py").write_text("local work\n")
    assert sync.apply(comms).receipt.after.head == synchronized.receipt.after.head
    assert (checkout.path / "owner.py").read_text() == "local work\n"
    repository.commit_change("Unpublished local work", "owner.py")
    with pytest.raises(GitCommandError):
        sync.apply(comms)
    with pytest.raises(StorageDenied):
        StorageProjection(rule, worker, comms).require_write(checkout.path / "owner.py")


# --- test_git_effect_directory.py ---

@pytest.mark.parametrize("command", [
    'for p in /home/ts/code/projects/*/; do git -C "$p" remote -v | grep -qi toad && echo "$p"; done',
    'git -C "$repo" status --short',
    'git --git-dir="$repo" log -1',
    'git -C "$repo" --work-tree="$tree" diff --stat',
])
def test_read_only_git_does_not_resolve_a_storage_destination(command: str, tmp_path: Path):
    assert shell_storage_effects(command, tmp_path) == ()


@pytest.mark.parametrize("command", [
    'git -C "$repo" reset --hard',
    'for p in /home/ts/code/projects/*/; do git -C "$p" reset --hard; done',
    'for p in /home/ts/code/projects/*/; do touch "$p/file"; done',
    'git --git-dir="$repo" commit -am change',
    'git --work-tree="$tree" checkout main',
    'for p in /home/ts/code/projects/*/; do git -C "$p" remote -v; touch "$p/file"; done',
    'git -C "$repo" remote -v > "$output"',
    'cd "$repo"; touch file',
])
def test_unresolved_write_destinations_still_fail(command: str, tmp_path: Path):
    with pytest.raises(StorageDenied, match="literal storage destination"):
        shell_storage_effects(command, tmp_path)


@pytest.mark.parametrize("command", [
    'git -C "$repo" clone source destination',
    'git -C "$repo" worktree add destination',
    'for p in /home/ts/code/projects/*/; do git -C "$p" worktree add destination; done',
    'git --git-dir="$repo" worktree remove destination',
])
def test_forbidden_git_operations_do_not_become_reads(command: str, tmp_path: Path):
    effects = shell_storage_effects(command, tmp_path)
    assert len(effects) == 1
    assert isinstance(effects[0], ForbiddenStorageEffect)


def test_loop_body_changes_directory_before_the_next_write(tmp_path: Path):
    effects = shell_storage_effects("for p in literal; do cd target; touch file; done", tmp_path)
    assert effects == (WriteStorageEffect((tmp_path / "target" / "file").resolve()),)


def test_loop_keyword_in_an_argument_does_not_become_a_command(tmp_path: Path):
    assert shell_storage_effects("echo do git -C '$repo' reset --hard", tmp_path) == ()


def test_git_write_uses_its_final_literal_directory(tmp_path: Path):
    effects = shell_storage_effects("git -C outer -C ../target reset --hard", tmp_path)
    assert effects == (WriteStorageEffect((tmp_path / "target").resolve()),)


# --- test_git_merge_base.py ---

def test_acquired_merge_bases_preserve_git_relations_and_the_ref_cut(tmp_path, monkeypatch):
    source = SourceRepository.create(tmp_path, RepositoryName("example", "merge-bases"))
    main, feature = source.main_commit, source.branch_commit
    tree = source.git(source.checkout, "write-tree").strip()

    def commit(message, *parents):
        return source.git_input(source.checkout, message + "\n", "commit-tree", tree,
                                *(arg for parent in parents for arg in ("-p", parent)))

    unrelated = commit("Separate root")
    left, right = commit("Left", main), commit("Right", main)
    first, second = commit("First merge", left, right), commit("Second merge", right, left)

    def read(*heads):
        result = CheckoutHistory.capture(Checkout(source.checkout))
        result.include(*heads)
        return result

    def forbid_graph(_):
        raise AssertionError("One acquired head pair expanded unrelated retained history")

    with monkeypatch.context() as bounded:
        bounded.setattr(CheckoutHistory, "graph", property(forbid_graph))
        for a, b, expected in (
            (main, main, (main,)), (main, feature, (main,)),
            (feature, main, (main,)), (left, right, (main,)),
            (main, unrelated, ()),
        ):
            assert read(a, b).merge_base(a, b) == expected
        cut = read(main, feature)
        cut.require_read()
        source.git(source.checkout, "update-ref", "refs/heads/main", feature)
        assert cut.merge_base("main", "feature") == (main,)
        missing = "e" * 40
        with pytest.raises(GitCommandError):
            read(main, missing).merge_base(main, missing)

    # Multiple best bases still use the established graph-based winner ordering.
    ambiguous = read(first, second)
    assert set(ambiguous.merge_base(first, second)) == {left, right}
    assert "graph" in vars(ambiguous)


# --- test_git_version.py ---

def reporting_git(directory: Path, report: str) -> Path:
    """A git on PATH that reports one version and answers the local-environment probe."""
    directory.mkdir(parents=True, exist_ok=True)
    program = directory / "git"
    program.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "--version" ]; then echo "{report}"; fi\n'
        "exit 0\n"
    )
    program.chmod(0o755)
    return program


def test_a_partial_clone_refuses_git_older_than_its_reads_need(tmp_path: Path) -> None:
    program = reporting_git(tmp_path / "old", "git version 2.43.0")
    with pytest.raises(GitVersionUnsupported) as refused:
        PartialClone().read_options(program)
    assert (refused.value.found, refused.value.required) == (
        GitVersion(2, 43, 0), PartialClone.minimum_version)
    assert refused.value.program == program
    assert "2.43.0" in str(refused.value) and "2.44.0" in str(refused.value)


def test_a_full_clone_reads_on_any_git(tmp_path: Path) -> None:
    program = reporting_git(tmp_path / "old", "git version 2.43.0")
    assert FullClone().read_options(program) == ()
    assert GitLaunch.environment({"PATH": str(program.parent), "HOME": str(tmp_path)})["LC_ALL"] == "C"


@pytest.mark.parametrize("report", ("git version 2.44.0", "git version 2.47.1 (Apple Git-154)"))
def test_a_partial_clone_on_a_recent_git_refuses_lazy_fetches(tmp_path: Path, report: str) -> None:
    assert PartialClone().read_options(reporting_git(tmp_path / "new", report)) == ("--no-lazy-fetch",)


@pytest.mark.parametrize("report", ("2.44.0", "git version two"))
def test_an_unreadable_version_report_is_refused(report: str) -> None:
    with pytest.raises(ValueError):
        GitVersion.reported(report)


def test_an_unreadable_checkout_fails_its_read_and_is_probed_again(tmp_path: Path) -> None:
    subprocess.run(("git", "init", "-q", str(tmp_path)), check=True)
    config = tmp_path / ".git" / "config"
    readable = config.read_text()
    config.write_text(readable + "[unterminated\n")
    with pytest.raises(GitCommandError):
        Repo.git(tmp_path, "rev-parse", "--git-dir")
    config.write_text(readable)
    assert Repo.git(tmp_path, "rev-parse", "--git-dir").strip() == ".git"
    assert CloneShape.of(tmp_path) is CloneShape.shapes[tmp_path]


# --- test_installed_merge.py ---

def test_failed_git_is_not_a_negative_ancestry_result(tmp_path):
    with pytest.raises(GitCommandError):
        Repo(checkout=tmp_path / 'missing', github=RepositoryName.from_wire('test/repo')).contains('a' * 40)


def test_merge_preparation_acquires_objects_but_contains_never_fetches(tmp_path):
    origin, installed = tmp_path / 'origin', tmp_path / 'installed'
    origin.mkdir()
    git(origin, 'init', '-q', '-b', 'main')
    git(origin, 'commit', '-q', '--allow-empty', '-m', 'base')
    git(tmp_path, 'clone', '-q', str(origin), str(installed))
    git(origin, 'commit', '-q', '--allow-empty', '-m', 'merged later')
    sha = git(origin, 'rev-parse', 'HEAD')
    repo = Repo(checkout=installed, github=RepositoryName.from_wire('test/repo'))

    with pytest.raises(UnavailableCommitError, match=sha):
        repo.contains(sha)
    Repo.require_commits(installed, 'origin', sha)
    assert not repo.contains(sha)
    assert repo.contains(sha, sha)
    # Acquisition does not refresh refs; that is a separate explicit command effect.
    assert not repo.contains(sha, 'origin/main')
    with pytest.raises(UnavailableCommitError, match='b' * 40):
        repo.contains('b' * 40)


# --- test_live_thinking_reaches_subscribers.py ---

async def test_bus_turn_thinking_and_reply_reach_a_subscribed_viewer_live(tmp_path, native_runtime_package):
    async with native_backend_fixture(tmp_path, package=native_runtime_package) as native:
        await native.author_history()
        async with AsyncExitStack() as lifetime:
            agent, session = await lifetime.enter_async_context(
                native.open_owner(auto_wake=True))
            comms = agent._comms
            viewer = canonical_agent(comms, auto_wake=False)
            received = []

            class Viewer(AcpUpdateSink):
                async def publish_update(self, session_id, update):
                    received.append(update.model_dump(mode="json", by_alias=True, exclude_none=True))
                    return True

            viewer.on_connect(Viewer())
            proxy = viewer._create_runtime_proxy(comms.registry.require(session), session)
            await proxy.subscribe()
            lifetime.push_async_callback(viewer.shutdown)
            lifetime.push_async_callback(proxy.close)

            comms.threads.claim_thread('sender', tags=frozenset(), worktree=Checkout(native.project))
            native.provider.thinking = 'Checking each power of five in turn.'
            native.provider.text = 'Two hundred forty nine.'
            comms.messaging.send('sender', session, 'How many trailing zeros does 1000! have?')
            async with asyncio.timeout(60):
                await agent.inputs.drain_inbox(session)
                await reply_turn_finished(agent, session)
                while not any(update.get("sessionUpdate") == "agent_thought_chunk" for update in received):
                    await asyncio.sleep(0.05)

            def streamed(kind):
                return "".join(update["content"]["text"] for update in received
                               if update.get("sessionUpdate") == kind)

            assert streamed("agent_thought_chunk") == 'Checking each power of five in turn.'
            assert 'Two hundred forty nine.' in streamed("agent_message_chunk")


# --- test_mark_all_existing_reads.py ---

def test_mark_all_after_partial_reads_preserves_next_unread_message(tmp_path):
    comms = prepared(tmp_path)
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    first = comms.messaging.send('alice', '#team', 'already painted').message
    comms.messaging.send('bob', '#team', 'not painted').message
    page = comms.views.channel_display_page('#team', viewer=NamedViewer(viewer))
    selection = page.selection
    scope = selection.scope
    page = replace(page, selection=replace(selection, scope=replace(
        scope, displayed=scope.displayed.select({first.seq}))))
    comms.views.mark_page_read(page, worktree=Checkout(tmp_path))
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread['#team'].count == 1
    comms.views.mark_user_view_read('#any', worktree=Checkout(tmp_path))
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread['#team'].count == 0
    assert comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread['#any'].count == 0
    comms.messaging.send('alice', '#team', 'after the whole-bus cut')
    counts = comms.views.viewer_snapshot(Checkout(tmp_path)).channel_unread
    assert counts['#team'].count == counts['#any'].count == 1


# --- test_markdown_declarations.py ---

@pytest.fixture
def rule_document(tmp_path: Path) -> Path:
    path = tmp_path / "rules.md"
    path.write_text(
        "# Rules\n"
        "Opening text.\n"
        "\n"
        "- **First rule.** Start here.\n"
        "  This line continues the first rule.\n"
        "\n"
        "- **Second rule.** A different obligation.\n"
        "  This line continues the second rule.\n"
    )
    return path


@pytest.mark.parametrize("line,start,stop,name", [
    (4, 4, 7, "First rule."),
    (5, 4, 7, "First rule."),
    (6, 4, 7, "First rule."),
    (7, 7, 9, "Second rule."),
    (8, 7, 9, "Second rule."),
])
def test_markdown_rule_clause_owns_its_continuations(
    rule_document: Path, line: int, start: int, stop: int, name: str,
) -> None:
    declaration = FileLine(rule_document.name, line).declaration(rule_document.parent)
    assert declaration.at.line == start
    assert declaration.lines == range(start, stop)
    assert declaration.name == name


def test_recurrence_distinguishes_rules_but_keeps_the_same_rule(rule_document: Path) -> None:
    root = rule_document.parent
    first = FileLine(rule_document.name, 4)
    continuation = FileLine(rule_document.name, 5)
    second = FileLine(rule_document.name, 7)
    assert first.declaration(root) == continuation.declaration(root)
    assert first.declaration(root) != second.declaration(root)
    assert DeclarationDerivation.recurrence_refusal(second, first, root) == ""
    assert DeclarationDerivation.recurrence_refusal(continuation, first, root)


@pytest.mark.parametrize("fence", ["```", "~~~~"])
def test_fenced_examples_do_not_split_rule_clauses(tmp_path: Path, fence: str) -> None:
    path = tmp_path / "examples.md"
    path.write_text(
        "- **First rule.** Includes a code example.\n"
        f"{fence}\n"
        "- **Not a rule.** This is example data.\n"
        f"{fence}\n"
        "  Still the first rule.\n"
        "- **Second rule.** Starts here.\n"
    )
    first = FileLine(path.name, 1).declaration(tmp_path)
    assert first.lines == range(1, 6)
    assert FileLine(path.name, 3).declaration(tmp_path) == first
    assert FileLine(path.name, 5).declaration(tmp_path) == first
    assert FileLine(path.name, 6).declaration(tmp_path) != first


def test_non_rule_text_keeps_the_file_fallback(tmp_path: Path) -> None:
    path = tmp_path / "notes.md"
    path.write_text("Some prose.\nMore prose.\n")
    assert FileLine(path.name, 1).declaration(tmp_path) == FileLine(path.name, 2).declaration(tmp_path)


def test_python_keeps_its_innermost_declaration(tmp_path: Path) -> None:
    path = tmp_path / "owner.py"
    path.write_text("class Owner:\n    def action(self):\n        return 1\n")
    declaration = FileLine(path.name, 3).declaration(tmp_path)
    assert declaration.name == "action"
    assert declaration.lines == range(2, 4)


# --- test_order_declared_deletions.py ---

def test_file_line_scan_keeps_the_absolute_path():
    assert FileLine.scan('/home/ts/a.py:1', NoTeamProject()) == (FileLine('/home/ts/a.py', 1),)


# --- test_repository_test_environment.py ---

def committed_checkout(path: Path) -> Checkout:
    path.mkdir()
    Repo.git(path, 'init', '-q')
    Repo.git(path, 'remote', 'add', 'origin', f'https://github.com/example/{path.name}.git')
    (path / 'requirements-dev.txt').write_text('# No dependencies in this control.\n')
    Repo.git(path, 'add', 'requirements-dev.txt')
    Repo.git(path, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org',
             'commit', '-qm', 'declaration')
    return Checkout(path)


@pytest.mark.parametrize('separate_git_dir', [False, True])
def test_worktrees_share_main_environment(tmp_path: Path, separate_git_dir: bool):
    main = committed_checkout(tmp_path / 'main')
    if separate_git_dir:
        Repo.git(main.path, 'init', '--separate-git-dir', str(tmp_path / 'git-store'))
        Repo.git(main.path, 'config', 'core.worktree', str(main.path))
    linked = tmp_path / 'linked'
    Repo.git(main.path, 'worktree', 'add', '--detach', str(linked))
    other = Checkout(linked)
    assert main.test_environment == other.test_environment == main.path / '.venv'
    assert RepositoryEnvironment.of(main.path) == RepositoryEnvironment.of(linked)
    (linked / 'requirements-dev.txt').write_text('# Changed but not committed.\n')
    selected = DeclaredTestEnvironment(other, Path('requirements-dev.txt'))
    with pytest.raises(ValueError, match='Commit requirements-dev.txt'):
        selected.source()
    assert not main.test_environment.exists()
    (linked / 'requirements-dev.txt').write_text('# A different committed declaration.\n')
    Repo.git(linked, 'add', 'requirements-dev.txt')
    Repo.git(linked, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org',
             'commit', '-qm', 'different input')
    declaration, revision, _ = selected.source()
    assert declaration == linked / 'requirements-dev.txt'
    assert revision == Repo.git(linked, 'rev-parse', 'HEAD').strip()
    assert revision != Repo.git(main.path, 'rev-parse', 'HEAD').strip()
    with pytest.raises(ValueError, match='escape'):
        DeclaredTestEnvironment(other, main.path / 'requirements-dev.txt').source()


def test_bare_repository_does_not_borrow_sibling_prefix(tmp_path: Path):
    bare = tmp_path / 'bare.git'
    Repo.git(tmp_path, 'init', '--bare', '-q', str(bare))
    assert RepositoryEnvironment.of(bare).prefix == bare / 'test-environment'


def test_real_sync_and_live_user_protection(tmp_path: Path, test_uv: Path,
                                           integration_lease: LeaseStart):
    checkout = committed_checkout(tmp_path / 'repository')
    selected = DeclaredTestEnvironment(checkout, Path('requirements-dev.txt'))
    # The outer pytest already holds the host test lease. Adopt it through the same
    # owner as installer tests, rather than recursively asking for a new lease.
    def lent() -> LeaseStart:
        descriptors = integration_lease.descriptors()
        return InheritedTestRun(os.dup(descriptors[0])) if descriptors else integration_lease

    with InstallCommands() as commands:
        declaration, revision, digest = selected.source()
        prefix = selected.environment.prefix
        record = selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        assert record['completed'] is True
        assert json.loads(selected.environment.declaration_record.read_text()) == record
        assert selected.sync(commands, test_uv, Path(sys.executable), start=lent())['completed']
        selected.environment.declaration_record.unlink()
        adopted = selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        assert adopted['completed']
        retained = json.loads(Path(adopted['previous']).read_text())
        assert retained['receipt'] == ''
        assert retained['packages'] == []
        # This empty environment is a real user of the same prefix, including when
        # it is a child of this test process (installer retirement excludes children).
        python = LaunchRuntime.at_prefix(prefix).interpreter
        with subprocess.Popen([str(python), '-c', 'import sys; print("ready", flush=True); sys.stdin.read()'],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            assert child.stdout.readline().strip() == 'ready'
            with pytest.raises(ValueError, match='in use'):
                selected.require_unused()
            child.communicate('', timeout=10)
            assert child.returncode == 0
        selected.require_unused()
        # Source selection has no package-name copies in Core.
        assert declaration == checkout.path / 'requirements-dev.txt'
        assert revision and digest


def test_sync_cannot_select_another_registered_projects_repository(tmp_path: Path, comms):
    project = committed_checkout(tmp_path / 'project')
    unrelated = committed_checkout(tmp_path / 'unrelated')
    comms.registry.register(NativeThread(name='project-owner', tags=frozenset(), worktree=project))
    command = SyncTestEnvironmentCliCommand(
        caller=PeerCaller('project-owner'), project_thread='project-owner',
        checkout=unrelated.path, requirements=Path('requirements-dev.txt'))
    with pytest.raises(ValueError, match="not a worktree of project-owner's repository"):
        command.apply(comms)
    assert not project.test_environment.exists()
    assert not unrelated.test_environment.exists()
    comms.registry.set_team_project(RegisteredTeamProject(repos=(Repo.from_origin(unrelated.path),)))
    with pytest.raises(FileNotFoundError, match='missing.txt'):
        replace(command, requirements=Path('missing.txt')).apply(comms)
    assert not unrelated.test_environment.exists()


def test_shared_prefix_cannot_follow_an_unrelated_environment(tmp_path: Path):
    checkout = committed_checkout(tmp_path / 'repository')
    elsewhere = tmp_path / 'retained-environment'
    elsewhere.mkdir()
    marker = elsewhere / 'retained-source.py'
    marker.write_text('preserve me\n')
    checkout.test_environment.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError, match='physical prefix'):
        DeclaredTestEnvironment(checkout, Path('requirements-dev.txt')).require_unused()
    assert marker.read_text() == 'preserve me\n'


def test_locked_project_rebuilds_editable_modules_and_retains_old_sources(
        tmp_path: Path, test_uv: Path, integration_lease: LeaseStart):
    checkout = committed_checkout(tmp_path / 'project')
    package = checkout.path / 'fixture_package'
    package.mkdir()
    (package / '__init__.py').write_text('VALUE = 17\n')
    declaration = checkout.path / 'pyproject.toml'
    declaration.write_text('''[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"
[project]
name = "fixture-project"
version = "0.1.0"
requires-python = ">=3.12"
[project.optional-dependencies]
dev = ["packaging"]
[tool.setuptools]
packages = ["fixture_package"]
py-modules = []
''')
    def commit():
        Repo.git(checkout.path, 'add', 'pyproject.toml', 'uv.lock', 'fixture_package')
        Repo.git(checkout.path, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.org',
                 'commit', '-qm', 'project declaration')

    def lent() -> LeaseStart:
        descriptors = integration_lease.descriptors()
        return InheritedTestRun(os.dup(descriptors[0])) if descriptors else integration_lease

    selected = DeclaredTestEnvironment.selected(checkout, Path('pyproject.toml'), dependencies=TestEnvironmentDependencies(extras=('dev',)))
    python = selected.environment.prefix / 'bin/python'
    with InstallCommands() as commands:
        commands.run(test_uv, 'lock', '--project', checkout.path, '--python', sys.executable)
        commit()
        before = selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        assert before['completed']
        # Isolated mode and a foreign cwd prevent source-root imports hiding a stale finder.
        probe = ('import fixture_package, packaging, importlib.util; '
                 'assert fixture_package.VALUE == 17; '
                 'print(importlib.util.find_spec("fixture_trace") is not None)')
        assert commands.run(python, '-I', '-c', probe, cwd=tmp_path).strip() == 'False'
        selected.environment.declaration_record.unlink()
        declaration.write_text(declaration.read_text().replace('py-modules = []',
                                                              'py-modules = ["fixture_trace"]'))
        (checkout.path / 'fixture_trace.py').write_text('VALUE = 29\n')
        Repo.git(checkout.path, 'add', 'fixture_trace.py')
        commit()
        record = selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        assert record['completed']
        retained = json.loads(Path(record['previous']).read_text())
        assert any(package['name'] == 'fixture-project' for package in retained['packages'])
        assert str(checkout.path) in retained['sources']
        assert retained['receipt'] == ''
        assert commands.run(python, '-I', '-c', probe, cwd=tmp_path).strip() == 'True'
        assert commands.run(python, '-I', '-c',
                            'import fixture_trace; print(fixture_trace.VALUE)',
                            cwd=tmp_path).strip() == '29'
        saved = selected.environment.declaration_record.read_bytes()
        lock = checkout.path / 'uv.lock'
        old_lock = lock.read_bytes()
        lock.write_bytes(old_lock + b'\n# not committed\n')
        with pytest.raises(ValueError, match='Commit uv.lock'):
            selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        lock.write_bytes(old_lock)
        (package / '__init__.py').write_text('VALUE = 999\n')
        with pytest.raises(ValueError, match='Commit the project source'):
            selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        assert selected.environment.declaration_record.read_bytes() == saved
        (package / '__init__.py').write_text('VALUE = 17\n')
        declaration.write_text(declaration.read_text().replace('version = "0.1.0"', 'version = "0.2.0"'))
        commit()
        with pytest.raises(UpgradeRefused, match='lockfile.*updated'):
            selected.sync(commands, test_uv, Path(sys.executable), start=lent())
        assert selected.environment.declaration_record.read_bytes() == saved


# --- test_retained_commit_messages.py ---

def records(*texts):
    return tuple(GitCommit(str(index), (), float(index), text) for index, text in enumerate(texts))


def test_cached_revision_prefix_resolves_exactly_one_sorted_commit():
    commits = ("12340", "12345", "abcde")
    assert GitHistorySnapshot.resolves_once(commits, "12340")
    assert GitHistorySnapshot.resolves_once(commits, "abc")
    assert not GitHistorySnapshot.resolves_once(commits, "1234")
    assert not GitHistorySnapshot.resolves_once(commits, "missing")


@pytest.mark.parametrize('after', [
    records('P1 stable', 'new words'),
    records('P1 stable'),
    records('P1 stable', 'P3 changed same SHA', 'P4 new'),
    records('P1 stable', 'P2 old'),
    (),
])
def test_retained_postings_change_only_changed_original_messages(after):
    original = records('P1 stable', 'P2 old')
    before = CommitMessages(original)
    before_words = before.word_names
    with pytest.raises(TypeError):
        before.messages_by_sha['0'] = 'forged source'
    observed = Mock(wraps=CommitMessages.words)
    with patch.object(CommitMessages, 'words', observed):
        following = before.following(after)
        following_words = following.word_names
    previous = {record.sha: record.message.lower() for record in original}
    current = {record.sha: record.message.lower() for record in after}
    changed = {sha for sha in previous.keys() | current.keys() if previous.get(sha) != current.get(sha)}
    expected_reads = [message for source in (previous, current) for sha, message in source.items() if sha in changed]
    assert sorted(call.args[0] for call in observed.findall.call_args_list) == sorted(expected_reads)
    for token in ('p1', 'p2', 'p3', 'p4', 'stable', 'new words', 'changed same'):
        expected = frozenset(record.sha for record in after if re.search(
            r'(?<![a-z0-9_])' + re.escape(token) + r'(?![a-z0-9_])', record.message.lower()))
        assert following.naming(token) == expected
    assert before.naming('P2') == frozenset({'1'})
    assert before.word_names is before_words
    if 'stable' in following_words:
        assert following_words['stable'] is before_words['stable']
    with pytest.raises(TypeError):
        following_words['injected'] = frozenset()


@pytest.mark.parametrize('token', ['hello\nworld', 'hello\n', '\nworld', ' ', '', 'É'])
def test_phrase_boundaries_are_inside_each_original_message(token):
    commits = records('hello', 'world', ' É ')
    expected = frozenset(record.sha for record in commits if re.search(
        r'(?<![a-z0-9_])' + re.escape(token.lower()) + r'(?![a-z0-9_])', record.message.lower()))
    assert CommitMessages(commits).naming(token) == expected


def test_real_changed_ref_keeps_old_cut_and_reuses_unchanged_postings(tmp_path: Path):
    git = fixture_git.run
    main = tmp_path / 'main'
    main.mkdir()
    git(main, 'init', '--initial-branch=main')
    git(main, 'commit', '--allow-empty', '-m', 'P1 original')
    reads = RepositoryReads()
    earlier = reads.history_for(Checkout(main))
    old_answer = tuple(earlier.commits(('main',), selected=CommitsNaming('P1')))
    old_words = earlier.messages.word_names
    git(main, 'commit', '--allow-empty', '-m', 'P2 added')
    decoded = Mock(wraps=GitCommit.listed)
    with patch.object(GitCommit, 'listed', decoded):
        following = RepositoryReads.retaining(reads).history_for(Checkout(main))
        assert tuple(following.commits(('main',), selected=CommitsNaming('P1'))) == old_answer
        assert len(tuple(following.commits(('main',), selected=CommitsNaming('P2')))) == 1
    added = git(main, 'rev-parse', 'HEAD').strip()
    assert [call.args[0].split('\0', 1)[0] for call in decoded.call_args_list] == [added]
    fresh = CheckoutHistory.capture(Checkout(main)).graph
    assert tuple(following.graph.items()) == tuple(fresh.items())
    assert following.graph[old_answer[0].sha] is earlier.graph[old_answer[0].sha]
    assert following.messages.word_names['p1'] is old_words['p1']
    assert tuple(earlier.commits(('main',), selected=CommitsNaming('P2'))) == ()


def test_removed_history_drops_postings_without_changing_original_cut(tmp_path: Path):
    git = fixture_git.run
    main = tmp_path / 'main'
    main.mkdir()
    git(main, 'init', '--initial-branch=main')
    git(main, 'commit', '--allow-empty', '-m', 'P1 root')
    git(main, 'checkout', '-b', 'temporary')
    git(main, 'commit', '--allow-empty', '-m', 'P3 temporary')
    reads = RepositoryReads()
    earlier = reads.history_for(Checkout(main))
    original = tuple(earlier.commits(('temporary',), selected=CommitsNaming('P3')))
    git(main, 'checkout', 'main')
    git(main, 'branch', '-D', 'temporary')
    following = RepositoryReads.retaining(reads).history_for(Checkout(main))
    assert following.messages.naming('P3') == frozenset()
    assert tuple(earlier.commits(('temporary',), selected=CommitsNaming('P3'))) == original
    assert following.messages.word_names['p1'] is earlier.messages.word_names['p1']


def test_retention_does_not_acquire_new_graph_or_an_unused_word_index(tmp_path: Path):
    git = fixture_git.run
    main = tmp_path / 'main'
    main.mkdir()
    git(main, 'init', '--initial-branch=main')
    git(main, 'commit', '--allow-empty', '-m', 'word-only root')
    reads = RepositoryReads()
    earlier = reads.history_for(Checkout(main))
    earlier.graph
    assert earlier.messages.naming('word-only')
    git(main, 'commit', '--allow-empty', '-m', 'new root')
    original_git = Repo.git

    def without_graph(*args, **kwargs):
        assert 'rev-list' not in args
        return original_git(*args, **kwargs)

    observed = Mock(wraps=CommitMessages.words)
    with patch.object(Repo, 'git', without_graph), patch.object(CommitMessages, 'words', observed):
        following = RepositoryReads.retaining(reads).history_for(Checkout(main))
        assert following is not earlier
    observed.findall.assert_not_called()


def test_restart_cache_retains_exact_graph_and_postings_until_the_git_source_changes(
    tmp_path: Path,
):
    git = fixture_git.run
    main = tmp_path / 'main'
    main.mkdir()
    git(main, 'init', '--initial-branch=main')
    git(main, 'commit', '--allow-empty', '-m', 'P1 original')
    original = git(main, 'rev-parse', 'HEAD').strip()

    first = RepositoryReads().history_for(Checkout(main))
    # Order evidence retains short commit identities; the cache must retain the supplied
    # revision while proving that it resolves to exactly one captured full commit.
    first.include(original[:9])
    expected = tuple(first.commits(('main',), selected=CommitsNaming('P1')))
    assert (main / '.git' / GitHistoryCache.relative_path).is_file()

    scanned = Mock(wraps=CommitMessages.words)
    with patch.object(GitCommit, 'read', side_effect=AssertionError('cold graph read')), \
            patch.object(CommitMessages, 'words', scanned):
        restart_reads = RepositoryReads()
        restarted = restart_reads.history_for(Checkout(main))
        assert tuple(restarted.commits(('main',), selected=CommitsNaming('P1'))) == expected
        git(main, 'branch', 'cached-alias')
        retained = RepositoryReads.retaining(restart_reads).history_for(Checkout(main))
        assert retained is not restarted
        assert tuple(retained.commits(('main',), selected=CommitsNaming('P1'))) == expected
    scanned.findall.assert_not_called()

    git(main, 'commit', '--allow-empty', '-m', 'P2 added')
    added = git(main, 'rev-parse', 'HEAD').strip()
    acquired = Mock(wraps=GitCommit.read)
    with patch.object(GitCommit, 'read', acquired):
        advanced = RepositoryReads().history_for(Checkout(main))
        assert len(tuple(advanced.commits(('main',), selected=CommitsNaming('P2')))) == 1
    assert [call.args[1] for call in acquired.call_args_list] == [(added,)]

    git(main, 'config', 'core.useReplaceRefs', 'false')
    acquired = Mock(wraps=GitCommit.read)
    with patch.object(GitCommit, 'read', acquired):
        changed = RepositoryReads().history_for(Checkout(main))
        assert tuple(changed.commits(('main',), selected=CommitsNaming('P1'))) == expected
    assert [call.args[1] for call in acquired.call_args_list] == [(original, added)]


def test_restored_messages_following_keeps_positional_postings_without_expanding_word_names(
    tmp_path: Path,
):
    """Advancing a restored cache by one commit updates positional postings directly
    without expanding every word into nested immutables.Map trees on naming() lookups."""
    git = fixture_git.run
    main = tmp_path / 'main'
    main.mkdir()
    git(main, 'init', '--initial-branch=main')
    git(main, 'commit', '--allow-empty', '-m', 'P1 original')
    RepositoryReads().history_for(Checkout(main)).messages

    restarted_reads = RepositoryReads()
    restarted = restarted_reads.history_for(Checkout(main))
    assert len(tuple(restarted.commits(('main',), selected=CommitsNaming('P1')))) == 1
    assert CommitMessages.word_names.attrname not in restarted.messages.__dict__

    git(main, 'commit', '--allow-empty', '-m', 'P2 added')
    following = RepositoryReads.retaining(restarted_reads).history_for(Checkout(main))
    assert len(tuple(following.commits(('main',), selected=CommitsNaming('P1')))) == 1
    assert len(tuple(following.commits(('main',), selected=CommitsNaming('P2')))) == 1
    assert CommitMessages.word_names.attrname not in following.messages.__dict__


# --- test_retained_route_rank.py ---

def later_counts(comms, viewer):
    with comms.bus.snapshot(viewer=NamedViewer(viewer)) as (basis, source):
        return comms.bus.pending_counts_opened(source, basis)


def test_original_empty_cut_cannot_clear_later_deliveries(comms, tmp_path):
    comms.registry.declare(NativeThread("sender", frozenset(), Checkout(tmp_path)))
    viewer = comms.messaging.user_identity(Checkout(tmp_path)).name
    with comms.bus.snapshot(viewer=NamedViewer(viewer)) as (basis, source):
        assert source.revision() == 0
        message = comms.messaging.send("sender", viewer, "after empty capture").message
        # A nested read in this thread borrows the held snapshot (locked_store.py:993);
        # SQLiteReaders is per thread, so the later cut is taken from another one.
        with ThreadPoolExecutor(max_workers=1) as later:
            assert later.submit(later_counts, comms, viewer).result() == {"sender": 1}
        assert comms.bus.pending_counts_opened(source, basis) == {}
    assert comms.bus.bus.revision() == message.seq


# --- test_start.py ---

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX owner fixture")
async def test_real_stopped_owner_with_large_checkout_starts_through_shared_agent_tool(tmp_path, monkeypatch, pinned_native):

    monkeypatch.setenv("AGENT_COMMS_AGENT_MODELS", "test/model")
    monkeypatch.setenv("AGENT_COMMS_AGENT_BIN", "pi")
    Repo.git(tmp_path, "init", "-q")
    with (tmp_path / "existing-project-data").open("wb") as payload:
        payload.truncate(4 * 2**30)  # Sparse: exercises the old cap without allocating 4 GiB.
    source = tmp_path / "saved.jsonl"
    source.touch()
    comms = wire(tmp_path / "wire")
    comms.registry.storage_rule = replace(
        comms.registry.storage_rule, volume=tmp_path, floor_gib=0, memory_gib=0)
    declared = RegistrySessionLocation.from_path(str(source), comms.root)
    comms.registry.declare(NativeThread('worker', frozenset(), Checkout(tmp_path), session_file=declared))
    comms.registry.unregister("worker")
    try:
        result = await asyncio.to_thread(invoke_tool, comms, "comms_start", {"name": "worker"}, caller=NoThreadCaller())
        async with asyncio.timeout(10):
            while not socket_path(comms.root, result["pid"]).exists():
                assert comms.registry.require("worker").process_alive
                await asyncio.sleep(0.05)
        again = await asyncio.to_thread(invoke_tool, comms, "comms_start", {"name": "worker"}, caller=NoThreadCaller())
        assert not again["launched"] and again["pid"] == result["pid"]
        assert comms.registry.require("worker").session_file == declared.bound_to(comms.root)
    finally:
        await asyncio.to_thread(comms.owners.stop, "worker")


def test_start_and_allocating_tools_refuse_below_the_free_space_floor(tmp_path):
    rule = StorageRule(volume=tmp_path, floor_gib=2.0**40)  # above any real volume's free space
    comms = wire(tmp_path / "wire")
    thread = comms.registry.declare(NativeThread("worker", frozenset(), Checkout(tmp_path)))
    with pytest.raises(StorageDenied, match=re.escape(f"{rule.floor_gib:g} GiB free")):
        with rule.room_for_start(thread, comms.root):
            pytest.fail("A stopped owner must not start below the volume floor")
    with pytest.raises(StorageDenied, match=re.escape(f"{rule.floor_gib:g} GiB free")):
        StorageProjection(rule, thread, comms).check((AllocateStorageEffect(),))


# --- test_storage_room.py ---

def test_host_ledger_writer_carries_old_schema_and_preserves_peaks_and_claims(tmp_path):
    rule = StorageRule(volume=tmp_path)
    ledger = rule.room_ledger
    ledger.root.mkdir(parents=True)
    peak = WorkPeak(BuildRoomWork, RoomNeed(memory=1234, disk=5678))
    claim = RoomClaim(
        RoomTicket.mint(), str(tmp_path / "bus"),
        NativeThread("owner", frozenset(), Checkout(tmp_path), created_at=42.0).incarnation,
        ProcessIdentity.capture(os.getpid()), (BuildRoomWork,), WaitingRoomPhase(), 1.0,
    )
    with sqlite3.connect(ledger.path) as db:
        for row in (WorkPeak, RoomClaim):
            previous = row._table_sql()
            for column in row._columns:
                for check in column.storage.constraints(column.wire_name, column.annotation):
                    previous = previous.replace(f" CHECK ({check})", "")
            db.execute(previous)
        peak.insert(db)
        claim.insert(db)
    with ledger.snapshot() as db:
        assert WorkPeak.select(db) == [peak]
        assert RoomClaim.select(db) == [claim]
        ledger.require_schema(db)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            RoomClaim.delete(db)
    with ledger.writing() as db:
        assert WorkPeak.select(db) == [peak]
        assert RoomClaim.select(db) == [claim]


def copied_root(tmp_path):
    original = wire(tmp_path / 'original')
    for name in ('gate-one', 'gate-two'):
        original.registry.declare(NativeThread(name, frozenset(), Checkout(tmp_path),
            process_identity=ProcessIdentity.capture(os.getpid())), RunningThreadStatus())
    root = tmp_path / 'copied'
    shutil.copytree(original.root, root)
    comms = wire(root)
    comms.registry.storage_rule = StorageRule(volume=tmp_path, floor_gib=0, memory_gib=0,
        checkout_base=tmp_path, scratch_base=tmp_path / 'scratch')
    return comms


@pytest.mark.asyncio
async def test_cancelled_waiter_releases_only_its_own_claim(tmp_path):
    comms = copied_root(tmp_path)
    rule = comms.registry.storage_rule
    one, two = (comms.registry.require(name) for name in ('gate-one', 'gate-two'))
    first = await rule.wait_for_room((BuildRoomWork,), one, comms.root)
    # Every unmeasured kind calibrates alone while the first holds observed room.
    pending = asyncio.create_task(rule.wait_for_room((UnitStartRoomWork,), two, comms.root))
    await asyncio.sleep(.1)
    assert not pending.done()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    with rule.room_ledger.snapshot() as db:
        assert RoomClaim.count(db) == 1
    await asyncio.to_thread(first.finish)
    with rule.room_ledger.snapshot() as db:
        assert RoomClaim.count(db) == 0


@pytest.mark.asyncio
async def test_committed_release_wakes_a_waiter_without_os_refresh(tmp_path):
    comms = copied_root(tmp_path)
    rule = comms.registry.storage_rule
    one, two = (comms.registry.require(name) for name in ('gate-one', 'gate-two'))
    first = await rule.wait_for_room((BuildRoomWork,), one, comms.root)
    waiting = asyncio.create_task(rule.wait_for_room((UnitStartRoomWork,), two, comms.root))
    try:
        await asyncio.sleep(0.05)
        assert not waiting.done()
        await asyncio.to_thread(first.finish)
        second = await asyncio.wait_for(waiting, 0.5)
        await asyncio.to_thread(second.finish)
    finally:
        if not waiting.done():
            waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        await asyncio.to_thread(first.finish)


@pytest.mark.asyncio
async def test_a_run_alone_is_not_held_by_an_earlier_runs_peak(tmp_path):
    """2026-11-02: teammates' test runs waited an hour for room no other run held."""
    comms = copied_root(tmp_path)
    rule = comms.registry.storage_rule
    with rule.room_ledger.writing() as db:
        WorkPeak(TestGateRoomWork, RoomNeed(memory=2**60, disk=0)).insert(db)
    alone = await asyncio.wait_for(
        rule.wait_for_room((TestGateRoomWork,), comms.registry.require('gate-one'), comms.root), 1)
    await asyncio.to_thread(alone.finish)


@pytest.mark.asyncio
async def test_a_run_without_room_is_refused_with_the_numbers(tmp_path, monkeypatch):
    comms = copied_root(tmp_path)
    rule = comms.registry.storage_rule
    monkeypatch.setattr(type(rule), 'room_wait_seconds', 0.2)
    one, two = (comms.registry.require(name) for name in ('gate-one', 'gate-two'))
    first = await rule.wait_for_room((BuildRoomWork,), one, comms.root)
    try:
        with pytest.raises(StorageDenied, match=r"no room for Unit Start after 0s: .*other runs hold: gate-one \(Build\)"):
            await asyncio.wait_for(rule.wait_for_room((UnitStartRoomWork,), two, comms.root), 2)
        with rule.room_ledger.snapshot() as db:
            assert RoomClaim.count(db) == 1  # the refused waiter's claim is gone
    finally:
        await asyncio.to_thread(first.finish)


@pytest.mark.parametrize('command,kind', [
    ('python -B -m pytest x', TestGateRoomWork), ('pytest x', TestGateRoomWork),
    ('python /some/build_runtime.py', BuildRoomWork), ('build_runtime.py', BuildRoomWork),
])
def test_measured_command_declarations_select_one_effect(command, kind, tmp_path):
    effects = shell_storage_effects(command, tmp_path)
    assert len(effects) == 1 and effects[0].work == (kind,)


def test_waiting_sibling_wins_status_without_an_activity_copy(tmp_path):
    comms = copied_root(tmp_path)
    rule = comms.registry.storage_rule
    rule.room_ledger.root.mkdir(parents=True)
    thread = comms.registry.require('gate-one')
    ticket = RoomTicket.mint()
    with rule.room_ledger.writing() as db:
        RoomClaim(ticket, str(comms.root), thread.incarnation,
            ProcessIdentity.capture(os.getpid()), (TestGateRoomWork,), WaitingRoomPhase(), 0).insert(db)
    original = comms.agents.activity.current(thread.name)
    observed = comms.agents.activity_of(thread.name, snapshot=comms.registry.snapshot())
    assert observed.state == ActivityState.WAITING_FOR_ROOM
    assert comms.agents.activity.current(thread.name) == original
    rule.room_ledger.release(ticket)
    assert comms.agents.activity_of(thread.name, snapshot=comms.registry.snapshot()).state != observed.state


# --- test_team_repositories.py ---

@pytest.fixture
def configured_repositories(tmp_path: Path) -> tuple[Repo, ...]:
    repos = tuple(
        Repo(checkout=tmp_path / name, github=RepositoryName.from_wire(f"example/{name}"))
        for name in ("agent-comms", "toad")
    )
    for repo in repos:
        repo.checkout.mkdir()
    return repos


def test_configured_name_and_checkout_select_the_same_repository(configured_repositories):
    repositories = configured_repositories
    for repo in repositories:
        assert Repo.selected(repositories, repo.github.name).checkout == repo.checkout
        assert Repo.selected(repositories, str(repo.checkout)).checkout == repo.checkout
        assert Repo.selected(repositories, repo.github.to_wire()).checkout == repo.checkout
        assert Repo.selected(repositories, f"Example/{repo.github.name.upper()}").checkout == repo.checkout
    with pytest.raises(ValueError):
        Repo.selected(repositories, "other/agent-comms")


def test_existing_unconfigured_worktree_is_refused_with_configured_choices(
    configured_repositories, tmp_path,
):
    repositories = configured_repositories
    worktree = tmp_path / "fork-records--P408"
    worktree.mkdir()
    with pytest.raises(ValueError) as refusal:
        Repo.selected(repositories, str(worktree))
    message = str(refusal.value)
    assert str(worktree) in message
    for repo in repositories:
        assert repo.github.name in message
        assert str(repo.checkout) in message


def test_order_check_named_by_repository_binds_its_checkout_from_any_directory(
    configured_repositories, tmp_path, monkeypatch,
):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    agent_comms, _ = configured_repositories
    written = OrderCheck(Path("agent-comms"), "grep -c x src")
    with pytest.raises(ValueError):
        written.require_writable()
    bound = written.bound_in(RegisteredTeamProject(repos=configured_repositories))
    assert bound.directory == agent_comms.checkout
    bound.require_writable()
    with pytest.raises(ValueError):
        OrderCheck(Path("unregistered"), "grep -c x src").bound_in(
            RegisteredTeamProject(repos=configured_repositories))


