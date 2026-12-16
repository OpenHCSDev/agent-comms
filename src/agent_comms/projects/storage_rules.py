from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING


from agent_comms.errors import TodoError
from agent_comms.projects.checkout_allocations import (
    CheckoutAllocation,
    EditableCheckoutAllocation,
    StorageRule,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_history import RepositoryReads
from agent_comms.projects.git_errors import GitCommandError
from agent_comms.projects.repository_name import RepositoryName
from agent_comms.registry.thread_reads import StorageRuleLoader
from agent_comms.registry.threads import Thread

if TYPE_CHECKING:
    from agent_comms.planning.orders import TodoStore


@dataclass(frozen=True)
class HomeCheckoutAllocation(CheckoutAllocation):
    """The thread's own declared project: a launch source, or the work it was made for.

    A linked worktree (its `.git` is a file) is a checkout created for this thread, so
    writing in it needs no goal and no held order: the worktree declaration already says
    whose work it is. A non-Git project has the same declared owner and is editable without
    inventing a repository identity. The shared main checkout (its `.git` is a directory)
    is the live installation and no one thread's work, so it stays a read/launch source
    except while its holder keeps an open problem for the repository it hosts — the
    deliberate act the source-write refusal names. A cleared goal therefore cannot lock a
    teammate out of its own checkout or plain project.
    """

    @classmethod
    def read(cls, owner: Thread, path: Path, problem: str,
             suffix: str) -> Iterator[CheckoutAllocation]:
        if path == owner.project_path:
            yield cls()

    def owns_present(self, rule: StorageRule, owner: Thread, path: Path,
                     reads: RepositoryReads) -> bool:
        return path in owner.home_checkouts

    def edit_boundary(self, rule: StorageRule, owner: Thread, path: Path,
                      store: TodoStore, reads: RepositoryReads) -> frozenset[Path]:
        """The declared plain project or linked worktree is editable. A shared main
        checkout opens only while its holder keeps an open problem for its repository."""
        if not Checkout.git_roots(path):
            return frozenset({path})
        if (path / '.git').is_file():
            return frozenset({path})
        try:
            repository = reads.repository(path).github
        except (GitCommandError, TodoError):
            return frozenset()
        if any(repository in (current.repo, *current.order.source_repositories())
               for current in store.held_by(owner.incarnation)):
            return frozenset({path})
        return frozenset()


@dataclass(frozen=True)
class AdoptedCheckoutAllocation(EditableCheckoutAllocation):
    """An existing tree whose retired owner handed this incarnation its grant."""

    repository: RepositoryName

    @classmethod
    def read(cls, owner: Thread, path: Path, problem: str,
             suffix: str) -> Iterator[CheckoutAllocation]:
        for claim in owner.storage_roots.stored().adopted_checkouts:
            if claim.path == path:
                yield cls(claim.repository)

    def owns_declared(self, rule: StorageRule, owner: Thread, path: Path,
                      repository: RepositoryName, reads: RepositoryReads) -> bool:
        return self.repository == repository

    def owns_present(self, rule: StorageRule, owner: Thread, path: Path,
                     reads: RepositoryReads) -> bool:
        return reads.repository(path).github == self.repository


class CoreStorageRuleLoader(StorageRuleLoader):
    @classmethod
    def load(cls, root: Path) -> StorageRule:
        return StorageRule.load(root)
