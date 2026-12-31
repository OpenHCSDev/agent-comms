"""Order the declared carry steps by Git history and their dependency declarations."""

from __future__ import annotations

from dataclasses import dataclass
from graphlib import TopologicalSorter
from pathlib import Path
from typing import ClassVar

from agent_comms.execution.root_runtime import RootRuntimeStore
from agent_comms.installer.probes.carry import Carry
from agent_comms.installer.refusals import UpgradeRefused
from agent_comms.installer.runtime_resolution import RuntimeResolution
from agent_comms.installer.target_tree import STEPS
from agent_comms.projects.repo import Repo
from agent_comms.storage.locked_store import DependentDurableLockedStore, DocumentChange


@dataclass(frozen=True)
class CarryChain:
    """Every declared step, dependency order first and addition order for independent steps."""

    steps: tuple[type[Carry], ...]

    @classmethod
    def at(cls, tree: Path) -> CarryChain:
        """Import the tree's steps (its ``tools`` is on the path) and order them by the
        first-parent commit that added each file."""
        tree = tree.resolve()
        directory = tree / STEPS
        steps = [step for step in Carry.members_with(Carry) if step.module().parent == directory]
        log = Repo.git(
            tree,
            "log",
            "-m",
            "--first-parent",
            "--no-renames",
            "--diff-filter=A",
            "--reverse",
            "--name-only",
            "--format=",
            "HEAD",
            "--",
            str(STEPS),
        ).split()
        added = {Path(path): position for position, path in reversed(list(enumerate(log)))}
        unordered = sorted(
            step.declared_name for step in steps if step.module().relative_to(tree) not in added
        )
        if unordered:
            raise ValueError(f"{unordered} are not on the main line, so nothing orders them")
        ordered = sorted(steps, key=lambda step: added[step.module().relative_to(tree)])
        dependencies: dict[type[Carry], set[type[Carry]]] = {step: set() for step in ordered}
        for step in ordered:
            for later in step.precedes:
                if later in dependencies:
                    dependencies[later].add(step)
        sorter = TopologicalSorter(dependencies)
        sorter.prepare()
        emitted = []
        ready = set()
        while sorter.is_active():
            ready.update(sorter.get_ready())
            step = next(step for step in ordered if step in ready)
            ready.remove(step)
            emitted.append(step)
            sorter.done(step)
        return cls(tuple(emitted))

    @staticmethod
    def effective_revisions(checkout: Path, current: str, target: str) -> frozenset[str]:
        """Retain source transitions outside completely cancelled intervals.

        Equal complete trees close an interval anywhere after the installed
        state, not only when the final tree equals that installed state.
        The ordered tree path retains each transition's original revision.
        """
        current_tree: str = Repo.git(checkout, "rev-parse", f"{current}^{{tree}}").strip()
        commits: list[str] = Repo.git(
            checkout, "log", "--first-parent", "--reverse", "--format=%H %T",
            f"{current}..{target}",
        ).splitlines()
        effective = {current_tree: current}
        for entry in commits:
            revision, tree = entry.split()
            if tree in effective:
                while next(reversed(effective)) != tree:
                    effective.popitem()
            else:
                effective[tree] = revision
        return frozenset(effective.values())

    @staticmethod
    def require_crossed(checkout: Path, root: Path, target: str) -> None:
        """Refuse an unheld step deleted in the effective forward source interval:
        that step's work exists on no revision this install can run.
        The bus's runtime records the revision it was built from, and every step present
        there ran when it was installed. The checkout's HEAD is not that revision: a
        ``git pull`` moves it past steps the bus never ran."""
        current = RuntimeResolution.at(RootRuntimeStore.at(root).read().prefix).core_commit
        held = set(Repo.git(checkout, "ls-tree", "-r", "--name-only", current, "--",
                            str(STEPS)).split())
        present_at_target = set(Repo.git(checkout, "ls-tree", "-r", "--name-only", target, "--",
                                         str(STEPS)).split())
        effective = CarryChain.effective_revisions(checkout, current, target)
        deleted = Repo.git(
            checkout, "log", "-m", "--first-parent", "--no-renames", "--diff-filter=D",
            "--name-only", "--format=%x00%H", f"{current}..{target}", "--",
            f"{STEPS}/*.py",
        ).split("\x00")[1:]
        skipped = tuple(
            f"{path} (deleted by {commit[:12]}; install {commit[:12]}^ first)"
            for commit, *paths in (entry.split() for entry in deleted)
            if commit in effective
            for path in paths if path not in held and path not in present_at_target
        )
        if skipped:
            raise UpgradeRefused(
                f"This bus was last installed at {current[:12]} and never ran "
                f"{len(skipped)} retired carry step(s): {'; '.join(skipped)}")

    def unfinished_at(self, root: Path) -> CarryChain:
        """The steps this bus has not finished; a finished step is never dry-run again."""
        finished = FinishedCarryStore.at(root).read().steps
        return CarryChain(tuple(step for step in self.steps if step.declared_name not in finished))

    def finish_at(self, root: Path) -> None:
        """An accepted install leaves every step of its chain finished on its bus."""
        names = tuple(step.declared_name for step in self.steps)
        FinishedCarryStore.at(root).update(
            lambda finished: DocumentChange.to(
                FinishedCarries(tuple(dict.fromkeys((*finished.steps, *names))))
            )
        )


@dataclass(frozen=True)
class FinishedCarries:
    steps: tuple[str, ...] = ()
    """Declared names of the steps this bus finished, kept after a step leaves the tree."""


@dataclass(frozen=True, slots=True)
class FinishedCarryStore(DependentDurableLockedStore[FinishedCarries]):
    """The bus owns which carries it has run; installs read it instead of dry-running them."""

    filename: ClassVar[str] = "finished_carries.json"
    record_type = FinishedCarries

    def empty(self) -> FinishedCarries:
        return FinishedCarries()
