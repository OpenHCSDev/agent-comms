"""Consolidated projects behavioral regression suite (3 modules, 7 tests)."""

from __future__ import annotations

from pathlib import Path
import subprocess
import pytest
from python_introspect.nominal.field_codec import FieldCodec
from agent_comms.projects.checkout_changes import (
    execute_checkout_action,
    prepare_thread_checkout,
    read_checkout_changes,
)
from agent_comms.projects.checkout_changes_wire import (
    BranchDiffScope,
    CheckoutAction,
    CheckoutChanges,
    CommitCheckoutAction,
    CurrentCheckoutWorktreeMode,
    IsolatedWorktreeMode,
    RemoveWorktreeCheckoutAction,
    RestoreSnapshotCheckoutAction,
    SaveSnapshotCheckoutAction,
    WorkingTreeDiffScope,
)
from agent_comms.transport.served_tools.served import (
    ServedCommsCheckoutActionTool,
    ServedCommsCheckoutChangesTool,
)
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms_hooks import ToolRefusedError
import json
from agent_comms.comms import Comms
from agent_comms.messaging.channel_targets import ChannelTarget
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.storage_floor import StorageFloor
from agent_comms.registry.threads import ExternalThread, NativeThread
from agent_comms.resources.cli import GIB, HomeDiskLimit
from agent_comms.transport.tool_caller import ThreadCaller
from agent_comms.transport.tool_request import ServedRequest
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repo import Repo


# --- test_checkout_changes.py ---

def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)


def test_checkout_changes_reads_working_tree_and_branch_diffs_and_wire_codec(tmp_path: Path) -> None:
    repo = tmp_path / "demo"
    _init_git_repo(repo)
    subprocess.run(["git", "checkout", "-b", "feature/ui"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("hello\nworld\n", encoding="utf-8")
    (repo / "notes.txt").write_text("untracked line\n", encoding="utf-8")

    changes = read_checkout_changes(repo, scope=WorkingTreeDiffScope)
    assert changes.is_git_repo is True
    assert changes.branch == "feature/ui"
    assert changes.is_worktree is False
    paths = {f.path: f for f in changes.files}
    assert "README.md" in paths and paths["README.md"].added == 1
    assert "notes.txt" in paths and paths["notes.txt"].status == "?"
    assert "+world" in changes.diff
    assert "+untracked line" in changes.diff

    # Wire codec round-trip for CheckoutChanges & CheckoutAction
    encoded = FieldCodec.encode(changes)
    decoded = FieldCodec.decode(CheckoutChanges, encoded)
    assert decoded == changes
    action = CommitCheckoutAction("Add world and notes")
    assert FieldCodec.decode(CheckoutAction, FieldCodec.encode(action)) == action

    # Single-file diff scoping
    only_notes = read_checkout_changes(repo, scope=WorkingTreeDiffScope, file_path="notes.txt")
    assert "+untracked line" in only_notes.diff
    assert "+world" not in only_notes.diff

    # Non-git directory returns is_git_repo=False cleanly
    non_git = tmp_path / "plain"
    non_git.mkdir()
    plain = read_checkout_changes(non_git)
    assert plain.is_git_repo is False and plain.files == ()


def test_checkout_commit_action_and_branch_diff_and_isolated_worktree(comms, tmp_path: Path) -> None:
    repo = tmp_path / "sample-repo"
    _init_git_repo(repo)
    subprocess.run(["git", "checkout", "-b", "feature/changes"], cwd=repo, check=True, capture_output=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")

    # Empty message refuses cleanly
    with pytest.raises(ToolRefusedError, match="empty"):
        execute_checkout_action(comms, repo, CommitCheckoutAction("   "))

    # Commit via ServedCommsCheckoutActionTool
    result = ServedCommsCheckoutActionTool(
        checkout=str(repo),
        action=CommitCheckoutAction("Add app.py"),
    ).answered(comms)
    assert result.commit and "Add app.py" in result.summary

    # Working tree is now clean; branch diff against main shows app.py!
    wt = ServedCommsCheckoutChangesTool(
        checkout=str(repo), scope=WorkingTreeDiffScope
    ).apply(comms, HumanCaller())
    assert wt.files == ()
    branch_diff = ServedCommsCheckoutChangesTool(
        checkout=str(repo), scope=BranchDiffScope
    ).apply(comms, HumanCaller())
    assert branch_diff.base_ref == "main"
    assert [f.path for f in branch_diff.files] == ["app.py"]
    assert "+x = 1" in branch_diff.diff

    # WorktreeMode: Current vs Isolated creates real git worktree under storage_rule.checkout_base
    current = prepare_thread_checkout(comms, repo, "worker-a", CurrentCheckoutWorktreeMode)
    assert current.path == repo.resolve()
    isolated = prepare_thread_checkout(comms, repo, "worker-a", IsolatedWorktreeMode)
    assert isolated.path != repo.resolve()
    assert isolated.path.parent == comms.registry.storage_rule.checkout_base
    assert (isolated.path / ".git").is_file()
    wt_info = read_checkout_changes(isolated.path)
    assert wt_info.is_worktree is True and wt_info.branch == "wt/worker-a"
    # Re-requesting an isolated worktree for the same thread+repo reuses the canonical tree
    reused = prepare_thread_checkout(comms, repo, "worker-a", IsolatedWorktreeMode)
    assert reused.path == isolated.path

    # Non-invasive working-tree snapshots: save, mutate, restore cleanly (with automatic backup)
    (isolated.path / "README.md").write_text("v1 state\n", encoding="utf-8")
    saved_snap = execute_checkout_action(
        comms, isolated.path, SaveSnapshotCheckoutAction("Before refactor")
    )
    assert "Before refactor" in saved_snap.summary
    listed = read_checkout_changes(isolated.path).snapshots
    assert listed and listed[0].label == "Before refactor"
    snap_ref = listed[0].ref

    (isolated.path / "README.md").write_text("broken state\n", encoding="utf-8")
    (isolated.path / "stray.py").write_text("junk = 1\n", encoding="utf-8")
    restored = execute_checkout_action(
        comms, isolated.path, RestoreSnapshotCheckoutAction(snap_ref)
    )
    assert "Restored snapshot" in restored.summary
    assert (isolated.path / "README.md").read_text(encoding="utf-8") == "v1 state\n"
    assert not (isolated.path / "stray.py").exists()
    # Pre-restore backup was saved automatically
    assert any("Pre-restore backup" in s.label for s in read_checkout_changes(isolated.path).snapshots)

    # Worktree removal refuses while dirty, succeeds once clean
    with pytest.raises(ToolRefusedError, match="dirty"):
        execute_checkout_action(comms, isolated.path, RemoveWorktreeCheckoutAction())
    subprocess.run(["git", "checkout", "--", "README.md"], cwd=isolated.path, check=True)
    removed = execute_checkout_action(comms, isolated.path, RemoveWorktreeCheckoutAction())
    assert "Removed worktree" in removed.summary
    assert not isolated.path.exists()


def test_search_messages_tool_finds_channel_and_bus_wide_matches(comms, tmp_path: Path) -> None:
    import os
    from agent_comms.execution.process_platform import ProcessIdentity
    from agent_comms.projects.checkouts import Checkout
    from agent_comms.transport.served_tools.ui_reads import ServedCommsSearchMessagesTool

    project = tmp_path / "proj"
    project.mkdir()
    comms.threads.claim_thread(
        "sender", tags=frozenset(), worktree=Checkout(project), process=ProcessIdentity.capture(os.getpid())
    )
    comms.channels.create_tag("alpha")
    comms.messaging.send("sender", "#alpha", "Deploying the shiny widget to production")
    comms.messaging.send("sender", "#all", "Unrelated chatter about lunch")

    hit_all = ServedCommsSearchMessagesTool(query="shiny widget", target="#any").apply(
        comms, HumanCaller()
    )
    assert len(hit_all.hits) == 1
    assert hit_all.hits[0].target == "#alpha"
    assert "shiny widget" in hit_all.hits[0].snippet

    hit_miss = ServedCommsSearchMessagesTool(query="shiny widget", target="#all").apply(
        comms, HumanCaller()
    )
    assert hit_miss.hits == ()


# --- test_history_sender_filter.py ---

def test_comms_history_sender_filter_returns_human_owner_and_named_sender_turns(
    comms: Comms,
) -> None:
    comms.messaging.user_identity(Checkout(comms.root))
    comms.registry.declare(NativeThread("trainer", frozenset({"model"}), Checkout(comms.root)))
    comms.registry.declare(ExternalThread("eval", frozenset({"model"}), Checkout(comms.root)))
    comms.channels.create_tag("model")

    worktree = Checkout(comms.root)
    comms.messaging.send_user_message(ChannelTarget("#model"), "Directive 1: keep 4B default", worktree=worktree)
    for idx in range(5):
        comms.messaging.send("trainer", "#model", f"agent chatter {idx}")
    comms.messaging.send_user_message(ChannelTarget("#model"), "Directive 2: keep SFT adapter", worktree=worktree)
    comms.messaging.send("eval", "#model", "eval summary")
    comms.messaging.send_user_message(ChannelTarget("#model"), "Directive 3: native video required", worktree=worktree)

    caller = ThreadCaller("eval")
    tool = ServedRequest.member_named("comms_history")

    # 1-call human/owner verbatim pull skips all agent chatter.
    for selector in ("human", "owner", "user"):
        req = tool.decoded(comms, {"peer": "#model", "sender": selector, "limit": 10})
        reply, _, text = req.answered_parts(comms, caller)
        bodies = [m["text"] for m in reply["messages"]]
        assert bodies == [
            "Directive 3: native video required",
            "Directive 2: keep SFT adapter",
            "Directive 1: keep 4B default",
        ]
        assert "Directive 1: keep 4B default" in text
        assert "agent chatter" not in text

    # Pagination within filtered history works cleanly.
    page1_req = tool.decoded(comms, {"peer": "#model", "sender": "human", "limit": 2})
    p1_reply, _, _ = page1_req.answered_parts(comms, caller)
    assert [m["text"] for m in p1_reply["messages"]] == [
        "Directive 3: native video required",
        "Directive 2: keep SFT adapter",
    ]
    assert p1_reply["has_older"] is True

    page2_req = tool.decoded(
        comms, {"peer": "#model", "sender": "human", "limit": 2, "before": p1_reply["before"]},
    )
    p2_reply, _, _ = page2_req.answered_parts(comms, caller)
    assert [m["text"] for m in p2_reply["messages"]] == ["Directive 1: keep 4B default"]
    assert p2_reply["has_older"] is False

    # Named agent filter returns only that agent's turns.
    eval_req = tool.decoded(comms, {"peer": "#model", "sender": "eval", "limit": 10})
    e_reply, _, _ = eval_req.answered_parts(comms, caller)
    assert [m["text"] for m in e_reply["messages"]] == ["eval summary"]


def test_storage_floor_reads_storage_json_without_heavy_imports(tmp_path: Path) -> None:
    assert StorageFloor.read_floor_gib(tmp_path) == 10.0
    assert HomeDiskLimit(root=tmp_path).critical_bytes == 10 * GIB
    (tmp_path / "storage.json").write_text(json.dumps({"floor_gib": 25.0}))
    assert StorageFloor.read_floor_gib(tmp_path) == 25.0
    assert HomeDiskLimit(root=tmp_path).critical_bytes == 25 * GIB


# --- test_repo_immutable_answers.py ---

def _commit(checkout: Path, message: str) -> str:
    Repo.git(checkout, "-c", "user.name=t", "-c", "user.email=t@t", "commit",
             "--allow-empty", "-m", message)
    return Repo.git(checkout, "rev-parse", "HEAD").strip()


def test_commit_ancestry_is_answered_once_and_a_ref_follows_its_branch(tmp_path: Path) -> None:
    checkout = tmp_path / "repository"
    checkout.mkdir()
    Repo.git(checkout, "init", "-q")
    older = _commit(checkout, "older")
    newer = _commit(checkout, "newer")
    other = checkout.parent / "linked"
    Repo.git(checkout, "worktree", "add", "-q", "--detach", str(other), older)

    assert Repo.descends(checkout, older, newer)
    assert not Repo.descends(checkout, newer, older)
    before = Repo.commit_descends.cache_info()
    assert Repo.descends(other, older, newer), "a linked worktree shares its common directory's answer"
    assert not Repo.descends(other, newer, older)
    after = Repo.commit_descends.cache_info()
    assert (after.misses, after.hits) == (before.misses, before.hits + 2)

    assert not Repo.descends(other, newer, "HEAD")
    Repo.git(other, "checkout", "-q", "--detach", newer)
    assert Repo.descends(other, newer, "HEAD"), "HEAD moved, so its answer must too"
    assert Repo.commit_descends.cache_info() == after, "a ref never enters the answer cache"


def test_a_removed_worktree_stops_answering_liveness_after_ancestry_was_asked(tmp_path: Path) -> None:
    checkout = tmp_path / "repository"
    checkout.mkdir()
    Repo.git(checkout, "init", "-q")
    head = _commit(checkout, "only")
    other = checkout.parent / "linked"
    Repo.git(checkout, "worktree", "add", "-q", "--detach", str(other), head)
    assert Repo.descends(other, head, head)

    Repo.git(checkout, "worktree", "remove", str(other))

    with pytest.raises(GitCommandError):
        Checkout(other).common_dir


