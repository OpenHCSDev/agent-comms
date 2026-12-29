"""Git history, ref snapshots, commit graphs, and repository-scoped reads."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from agent_comms.projects.checkout_status import CheckoutStatus, GitHead
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.commit_graph import (
    BranchUpstream,
    CheckoutHistory,
    CommitFilter,
    CommitWalk,
    GitCommit,
)
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repo import Repo


class DetachedHead(BranchUpstream):
    """Git names a checkout on no branch `HEAD`, as during a rebase; it declares no upstream."""


class RepositoryReads:
    """A pass's repository reads, keyed by Git's common directory, not worktree aliases."""

    def __init__(self) -> None:
        self._statuses: dict[Path, CheckoutStatus] = {}
        self._histories: dict[Path, CheckoutHistory] = {}
        self._worktree_histories: dict[Path, CheckoutHistory] = {}
        self._common_dirs: dict[Path, Path] = {}
        self._remote_cuts: dict[Path, dict[str, dict[str, tuple[str, ...]]]] = {}

    @classmethod
    def retaining(cls, previous: RepositoryReads) -> Self:
        """Retain a repository cut while refs, every worktree HEAD and walk policy agree.

        Packed refs alone cannot observe loose refs, detached HEADs or worktree births.
        A cut owns refs, heads and policy before any consumer happens to ask for its graph;
        graph consumption is not the identity of that source.  Changed cuts keep only the
        derived graph/message work whose own acquisition contracts allow it.
        """
        retained: dict[Path, CheckoutHistory] = {}
        successors: dict[int, CheckoutHistory] = {}
        for common_dir, history in previous._histories.items():
            history.retain_if_observed(retained, common_dir, successors)
        reads = cls()
        reads._histories = retained
        reads._worktree_histories = {
            path: successor
            for path, history in previous._worktree_histories.items()
            if (successor := successors.get(id(history))) is not None
            and path in successor.heads
        }
        reads._statuses = previous._statuses
        previous._statuses = {}
        return reads

    def status_for(self, checkout: Checkout, head: GitHead) -> CheckoutStatus:
        checkout = checkout.resolved()
        retained = self._statuses.pop(checkout.path, None)
        if retained is not None:
            try:
                following = retained.following(head)
                if following is not None:
                    self._statuses[checkout.path] = following
                    return following
            except BaseException:
                retained.close()
                raise
            retained.close()
        captured = CheckoutStatus.capture(checkout, head)
        self._statuses[checkout.path] = captured
        return captured

    def close(self) -> None:
        statuses, self._statuses = self._statuses, {}
        for status in statuses.values():
            status.close()

    def __del__(self) -> None:
        self.close()

    def common_dir_for(self, checkout: Checkout) -> Path:
        """Git's shared common directory, without capturing a history cut before fetches."""
        checkout = checkout.resolved()
        if checkout.path in self._worktree_histories:
            return self._worktree_histories[checkout.path].checkout.common_dir
        common = self._common_dirs.get(checkout.path)
        if common is None:
            common = checkout.common_dir
            self._common_dirs[checkout.path] = common
        return common

    def remote_cuts(self, checkout: Checkout) -> dict[str, dict[str, tuple[str, ...]]]:
        """Each remote's published refs: worktrees of one repository share their remotes.
        Resolving the common directory does not capture a history cut, so a following fetch
        (require_commits / unservable_commits) cannot invalidate a cut taken before it."""
        return self._remote_cuts.setdefault(self.common_dir_for(checkout), {})

    def repository(self, path: Path) -> Repo:
        """The common directory's identity, acquired once within this pass."""
        return self.history_for(Checkout(path)).repository

    def history_for(self, checkout: Checkout) -> CheckoutHistory:
        """One cut per common directory, shared by every worktree it listed. A worktree added
        after that cut is in none of its listings, so it reads a cut of its own: on 2026-10-30
        every new order's worktree (claude-nra--P1067) killed the heartbeat pass that saw it
        mid-read, because head_for found no HEAD for it in the stale listing."""
        checkout = checkout.resolved()
        if checkout.path not in self._worktree_histories:
            common = self._common_dirs.get(checkout.path)
            if common is None:
                common = checkout.common_dir
                self._common_dirs[checkout.path] = common
            if common not in self._histories:
                try:
                    self._histories[common] = CheckoutHistory.capture(checkout)
                except (GitCommandError, OSError) as error:
                    logging.getLogger(__name__).debug("Git history deferred: %s", error)
                    # Keep acquisition lazy so the requested answer reports its own
                    # unreadable ref, policy or boundary source, as before retention.
                    self._histories[common] = CheckoutHistory(checkout)
            history = self._histories[common]
            self._worktree_histories.update((path, history) for path in history.heads)
            if checkout.path not in history.heads:
                try:
                    history = CheckoutHistory.capture(checkout)
                except (GitCommandError, OSError):
                    history = CheckoutHistory(checkout)
            self._worktree_histories[checkout.path] = history
        return self._worktree_histories[checkout.path]


@dataclass(frozen=True)
class CommitsNaming(CommitFilter):
    """The commits that name a token, such as a problem's ID."""

    token: str

    def commits(self, history: CheckoutHistory, walk: CommitWalk) -> Iterator[GitCommit]:
        naming = history.messages.naming(self.token)
        return walk.naming(naming)

