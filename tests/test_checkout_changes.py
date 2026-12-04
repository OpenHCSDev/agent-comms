"""Tests for checkout git changes, checkout actions, and NewThread isolated worktree mode."""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from agent_comms.nominal.field_codec import FieldCodec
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
    WorkingTreeDiffScope,
)
from agent_comms.transport.served_tools.served import (
    ServedCommsCheckoutActionTool,
    ServedCommsCheckoutChangesTool,
)
from agent_comms.transport.tool_caller import HumanCaller
from agent_comms_hooks import ToolRefusedError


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
