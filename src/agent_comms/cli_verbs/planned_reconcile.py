from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from agent_comms.cli_support.store_reconcile import StoreReconcileCliCommand
from agent_comms.cli_verbs.cli_result import CliResult
from agent_comms.nominal.field_codec import Argument
from agent_comms.projects.checkout_allocations import StorageRule
from agent_comms.storage.locked_store import LiveFilesRequest
from agent_comms.storage.typed_table import ExternalStore, ReconciledFile, StoreRewrite


@dataclass(frozen=True)
class PlannedStoresResult(CliResult):
    """Target-only rewrite plans; outgoing reconcile replies remain unchanged."""

    rewrites: tuple[StoreRewrite, ...]

    @property
    def rewritten(self) -> tuple[Path, ...]:
        return tuple(rewrite.path for rewrite in self.rewrites)

    @property
    def backup_files(self) -> tuple[Path, ...]:
        return tuple(path for rewrite in self.rewrites for path in rewrite.backup_files())


@dataclass(frozen=True, kw_only=True)
class PlannedReconcileCliCommand(
    StoreReconcileCliCommand[PlannedStoresResult], declared_name="planned-reconcile",
):
    carrying: Annotated[tuple[type[ExternalStore], ...], Argument(options={"nargs": "*"})] = ()
    """These declarations are validated after their pending carries, not before them."""
    help = ("Name every store reconcile-stores would rewrite, reading each without writing; "
            "the installer backs them up and checks them against its rehearsal first")

    def answer(self, root: Path) -> PlannedStoresResult:
        """A store outside the bus that the target's writer could not open refuses the plan."""
        stores = tuple(set(ExternalStore.members_with(ExternalStore)) - set(self.carrying))
        ExternalStore.practice_openings(
            LiveFilesRequest(root), scratch=StorageRule.load(root).scratch_base, stores=stores)
        rewrites: list[StoreRewrite] = []
        for path, owner in sorted(ReconciledFile.existing_in(root).items()):
            schema = owner.schema_at(path)
            with closing(owner.read_snapshot(path)) as db:
                rewrites.extend(schema.reconcile_plan(db, path.relative_to(root)))
        return PlannedStoresResult(tuple(rewrites))
