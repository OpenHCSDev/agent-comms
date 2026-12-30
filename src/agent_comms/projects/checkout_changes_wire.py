"""Lightweight wire types for checkout git changes, worktree mode, and checkout actions.

Kept free of server-side git/subprocess/registry imports so client frontends can import
these types directly without pulling server modules.
"""

from __future__ import annotations

from collections.abc import Mapping

from abc import abstractmethod
from dataclasses import dataclass
from typing import ClassVar, Protocol

from metaclass_registry.declared_family import DeclaredFamily

from python_introspect.nominal.field_codec import FrozenRecordMember, TaggedRecordMember
from agent_comms.transport.tool_result import ToolResult


class DiffScopeReader(Protocol):
    """Server-side reader invoked polymorphically by a ``DiffScope`` member."""

    def read_working_tree(
        self, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]: ...

    def read_branch_diff(
        self, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]: ...


class DiffScope(DeclaredFamily, affix="DiffScope"):
    """Which diff a Changes view reads for a checkout."""

    family_discriminator: ClassVar[str] = "diff_scope"
    title: ClassVar[str] = ""

    @classmethod
    @abstractmethod
    def read_with(
        cls, reader: DiffScopeReader, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]: ...


class WorkingTreeDiffScope(DiffScope, declared_name="working_tree"):
    """Uncommitted staged, unstaged, and untracked changes in the checkout."""

    title = "Working tree"

    @classmethod
    def read_with(
        cls, reader: DiffScopeReader, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]:
        return reader.read_working_tree(file_path)


class BranchDiffScope(DiffScope, declared_name="branch"):
    """All commits on the current branch relative to its merge-base with main."""

    title = "Branch vs main"

    @classmethod
    def read_with(
        cls, reader: DiffScopeReader, file_path: str
    ) -> tuple[str, tuple[CheckoutFileChange, ...], str]:
        return reader.read_branch_diff(file_path)


class WorktreePreparer[Prepared](Protocol):
    """Server-side preparer invoked polymorphically by a ``WorktreeMode`` member."""

    def use_current(self) -> Prepared: ...

    def create_worktree(self) -> Prepared: ...


class WorktreeMode(DeclaredFamily, affix="WorktreeMode"):
    """Whether a new thread runs in the selected checkout or a fresh git worktree."""

    family_discriminator: ClassVar[str] = "worktree_mode"
    title: ClassVar[str] = ""

    @classmethod
    @abstractmethod
    def prepare[Prepared](cls, preparer: WorktreePreparer[Prepared]) -> Prepared: ...


class CurrentCheckoutWorktreeMode(WorktreeMode, declared_name="current"):
    """Use the selected project checkout directly."""

    title = "Current checkout"

    @classmethod
    def prepare[Prepared](cls, preparer: WorktreePreparer[Prepared]) -> Prepared:
        return preparer.use_current()


class IsolatedWorktreeMode(WorktreeMode, declared_name="worktree"):
    """Create an isolated git worktree under the storage rule's checkout base."""

    title = "New git worktree"

    @classmethod
    def prepare[Prepared](cls, preparer: WorktreePreparer[Prepared]) -> Prepared:
        return preparer.create_worktree()


@dataclass(frozen=True)
class CheckoutFileChange(FrozenRecordMember):
    """One modified, added, deleted, or untracked file in a checkout diff."""

    path: str
    status: str
    added: int = 0
    removed: int = 0

    @classmethod
    def from_numstat(
        cls,
        path: str,
        status: str,
        stats: Mapping[str, tuple[int, int]],
    ) -> CheckoutFileChange:
        added, removed = stats.get(path, (0, 0))
        return cls(path=path, status=status, added=added, removed=removed)


@dataclass(frozen=True)
class TurnSnapshot(FrozenRecordMember):
    """One lightweight git-tree checkpoint saved under ``refs/agent-comms/checkpoints/``."""

    ref: str
    label: str
    commit: str
    timestamp: str = ""

    @classmethod
    def from_ref(cls, ref: str, label: str, commit: str, timestamp: str = "") -> TurnSnapshot:
        return cls(ref=ref, label=label or ref, commit=commit, timestamp=timestamp)


@dataclass(frozen=True)
class CheckoutChanges(ToolResult):
    """Live git status, changed files, unified diff, and snapshots for one checkout."""

    checkout: str
    is_git_repo: bool
    branch: str = ""
    head_sha: str = ""
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    is_worktree: bool = False
    base_ref: str = ""
    pr_url: str = ""
    files: tuple[CheckoutFileChange, ...] = ()
    snapshots: tuple[TurnSnapshot, ...] = ()
    diff: str = ""
    selected_path: str = ""
    scope: type[DiffScope] = WorkingTreeDiffScope

    @classmethod
    def not_a_repo(cls, checkout: str, scope: type[DiffScope]) -> CheckoutChanges:
        return cls(checkout=checkout, is_git_repo=False, scope=scope)


class CheckoutActionExecutor(Protocol):
    """Server-side executor invoked polymorphically by a ``CheckoutAction`` member."""

    def commit(self, message: str) -> CheckoutActionResult: ...

    def push(self) -> CheckoutActionResult: ...

    def create_pr(self, title: str, body: str) -> CheckoutActionResult: ...

    def checkpoint(self, thread: str) -> CheckoutActionResult: ...

    def save_snapshot(self, label: str) -> CheckoutActionResult: ...

    def restore_snapshot(self, ref: str) -> CheckoutActionResult: ...

    def remove_worktree(self) -> CheckoutActionResult: ...


@dataclass(frozen=True)
class CheckoutAction(
    FrozenRecordMember,
    TaggedRecordMember,
    DeclaredFamily,
    affix="CheckoutAction",
):
    """One human-initiated git action on a checkout (commit, push, PR, checkpoint)."""

    family_discriminator: ClassVar[str] = "checkout_action"

    @abstractmethod
    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult: ...


@dataclass(frozen=True)
class CommitCheckoutAction(CheckoutAction, declared_name="commit"):
    """Stage working-tree changes (excluding unowned nested repos) and commit."""

    message: str

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.commit(self.message)


@dataclass(frozen=True)
class PushCheckoutAction(CheckoutAction, declared_name="push"):
    """Push the current branch to origin, setting upstream tracking if needed."""

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.push()


@dataclass(frozen=True)
class CreatePullRequestCheckoutAction(CheckoutAction, declared_name="create_pr"):
    """Push the current branch and create a GitHub pull request via ``gh``."""

    title: str = ""
    body: str = ""

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.create_pr(self.title, self.body)


@dataclass(frozen=True)
class CheckpointCheckoutAction(CheckoutAction, declared_name="checkpoint"):
    """Commit and push a thread's worktree to its checkpoint branch."""

    thread: str

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.checkpoint(self.thread)


@dataclass(frozen=True)
class SaveSnapshotCheckoutAction(CheckoutAction, declared_name="save_snapshot"):
    """Capture the checkout's full working tree into a non-invasive git snapshot ref."""

    label: str = ""

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.save_snapshot(self.label)


@dataclass(frozen=True)
class RestoreSnapshotCheckoutAction(CheckoutAction, declared_name="restore_snapshot"):
    """Restore the checkout's working tree to a previously captured snapshot ref."""

    ref: str

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.restore_snapshot(self.ref)


@dataclass(frozen=True)
class RemoveWorktreeCheckoutAction(CheckoutAction, declared_name="remove_worktree"):
    """Safely remove a clean linked git worktree."""

    def execute(self, executor: CheckoutActionExecutor) -> CheckoutActionResult:
        return executor.remove_worktree()


@dataclass(frozen=True)
class CheckoutActionResult(ToolResult):
    """Outcome of one human-initiated checkout git action."""

    summary: str
    url: str = ""
    commit: str = ""
