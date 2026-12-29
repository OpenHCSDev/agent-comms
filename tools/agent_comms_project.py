"""agent-comms as NominalRefactorAdvisor's measured project: its facts, each derived from the
declaration that owns it here, and the one measure only it has, the type check of its stack
clients.

The NRA gate's entry (nra_gate.py) measures an AgentCommsProject of its checkout; NRA's
audit package itself never imports agent-comms."""

from __future__ import annotations

import argparse
import ast
import dataclasses
import inspect
import json
import os
import shutil
import sys
import tempfile
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Callable
from concurrent.futures import Executor
from dataclasses import dataclass
from functools import cache, partial
from pathlib import Path
from subprocess import CompletedProcess

import stored_formats
from metaclass_registry.declared_family import DeclaredFamily
from module_layers import PACKAGE, ClientSources, MaterializedClients, StackClient
from nominal_refactor_advisor import audit

import agent_comms
from agent_comms.coordination import schema as coordination_schema
from agent_comms.execution.child_process import ForkedProcessPool, SpawnedProcess
from agent_comms.execution.process_platform import ProcessName
from agent_comms.execution.launch_runtime import RestoredRuntime
from agent_comms.installer.core_stamp import WheelStamp
from agent_comms.installer.probes.carry import Carry
from agent_comms.installer.runtime_resolution import StackSources
from agent_comms.installer.target_tree import STEPS
from agent_comms.nominal import field_codec
from agent_comms.nominal.field_codec import boundary_decoder
from agent_comms.planning.phase_evidence import MainTree, NominalCensus
from agent_comms.planning.plan_phase_base import PlanPhase
from agent_comms.planning.plan_reading import PlanReading
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.git_history import CheckoutHistory
from agent_comms.projects.head_review import Side as CutSide
from agent_comms.projects.repo import Repo
from agent_comms.storage import locked_store, store_files, typed_table
from agent_comms_hooks import process_claim

SOURCES = Path(inspect.getfile(agent_comms)).parents[1]
REPOSITORY = SOURCES.parent
READER = Path(inspect.getfile(stored_formats)).relative_to(REPOSITORY)
NRA_GATE_PROCESS = ProcessName("ac-nra-gate")


class StoredFormatReader(ABC):
    """Where the reader that declares a revision's stored formats comes from. The measured
    project declares it once; nothing probes a revision for one."""

    @abstractmethod
    def place(self, project: AgentCommsProject, ref: str, tree: Path) -> None:
        """Write the reader to its path under the extracted revision."""


class RevisionReader(StoredFormatReader):
    """agent-comms measuring itself: each revision runs its own reader, because a head's
    reader may import modules only that head declares (#3576 moved field_codec under
    nominal). The audit it imports is the installed NominalRefactorAdvisor's. A revision
    without a reader fails loud."""

    def place(self, project: AgentCommsProject, ref: str, tree: Path) -> None:
        project.extract(ref, tree, str(READER))


class CheckoutReader(StoredFormatReader):
    """A client repository such as Toad ships no reader; the gate checkout's own reads its
    modules, importing agent_comms from that checkout."""

    def place(self, project: AgentCommsProject, ref: str, tree: Path) -> None:
        (tree / READER).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPOSITORY / READER, tree / READER)


@dataclass(frozen=True)
class AgentCommsProject(audit.project.Project[PlanPhase]):
    """agent-comms' own facts, read from the modules that declare them."""

    reader: StoredFormatReader = RevisionReader()
    clients: ClientSources = ClientSources()
    """Where the compared revisions' stack clients come from: the head's declared stack,
    cloned once, unless CI already materialized each side's exact cut."""

    @classmethod
    def from_arguments(cls, root: Path) -> tuple[AgentCommsProject, list[str]]:
        """This checkout measured with the clients its command line names, and the arguments
        left for the audit's own command line. --ci-inputs names the integration entrypoint's
        already-materialized exact source input."""
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument(
            "--ci-inputs", dest="clients", default=ClientSources(),
            type=lambda directory: MaterializedClients.read(
                Path(directory).resolve(), uv=StackSources.frontend(),
                python=Path(sys.executable)),
            help="use the integration entrypoint's already-materialized exact source input")
        known, rest = parser.parse_known_args()
        return cls(root, clients=known.clients), rest

    probe = (
        "import importlib.util, os, sys; sys.path[:0] = sys.argv[2].split(os.pathsep); "
        "spec = importlib.util.spec_from_file_location('stored_formats', sys.argv[1]); "
        "module = sys.modules[spec.name] = importlib.util.module_from_spec(spec); "
        "spec.loader.exec_module(module); "
        "module.main(sys.argv[3:])"
    )
    """The revision's own reader, loaded by file, over only the revision's own source: a tools
    directory on the path would resolve the revision's bare imports into this one's tree."""

    def cache_directory(self) -> Path:
        return Path.home() / ".cache/agent-comms/nra-gate"

    def source_roots(self) -> tuple[Path, ...]:
        return (Path(inspect.getfile(stored_formats)).parent, SOURCES)

    def pool(self, workers: int) -> Executor:
        return ForkedProcessPool(workers, NRA_GATE_PROCESS)

    def run(self, command: tuple[str, ...], *, cwd: Path, env: dict[str, str],
            timeout: float) -> CompletedProcess[bytes]:
        return SpawnedProcess.run(command, cwd=cwd, env=env, timeout=timeout)

    def lock_owners(self) -> tuple[str, ...]:
        return tuple(Path(source).relative_to(SOURCES).as_posix()
                     for source in (store_files.__file__, locked_store.__file__, process_claim.__file__))

    def lock_functions(self) -> frozenset[str]:
        return frozenset(function.__name__
                         for function in (store_files._store_lock, store_files._async_store_lock))

    def absence_boundaries(self) -> tuple[Callable[..., object], ...]:
        return (boundary_decoder,)

    def mechanism_modules(self) -> frozenset[Path]:
        # Our own modules are named by their files; Toad's live in another repository, by path.
        return frozenset((
            *(Path(inspect.getfile(module)).relative_to(REPOSITORY)
              for module in (field_codec, typed_table, coordination_schema)),
            *(Path("src", "toad", module) for module in ("agent_schema.py", "db.py")),
        ))

    def selecting_calls(self) -> frozenset[str]:
        return frozenset({DeclaredFamily.member_named.__name__})

    def stored_formats(
        self, ref: str, root: str, changed: set[str]
    ) -> dict[str, audit.project.StoredFormat]:
        package = Path(root)
        while self.tracks(ref, str(package / "__init__.py")):
            package = package.parent
        modules = [".".join(Path(path).relative_to(package).with_suffix("").parts)
                   for path in sorted(changed)]
        with tempfile.TemporaryDirectory(prefix="gate-formats-") as scratch:
            tree = Path(scratch)
            self.extract(ref, tree, str(package))
            self.reader.place(self, ref, tree)
            sources = audit.gate.Compared.source_paths(root, tree)
            for stamp in tree.rglob("package_stamp.py"):
                WheelStamp.of_source(tree / package, self.revision(ref),
                                     source_paths=sources).write(stamp)
            paths = dict.fromkeys((str(tree / package), *sources))
            result = SpawnedProcess.run(
                (sys.executable, "-c", self.probe, str(tree / READER),
                 os.pathsep.join(paths), *modules), cwd=scratch,
                env=audit.gate.Compared.environment(root, tree), timeout=300,
            )
        if result.returncode:
            raise ValueError(f"stored formats could not be read at {ref}: {result.stderr.decode()}")
        return {name: audit.project.StoredFormat.declared(**form)
                for name, form in json.loads(result.stdout).items()}

    def carried(self, base: str, head: str) -> bool:
        """A carry step is a module under STEPS declaring a member of the Carry family."""
        added = {path for change in self.changes(base, head, str(STEPS)) for path in change.added()
                 if self.python(path)}
        return bool(added & self.carry_steps(head))

    def carry_steps(self, head: str) -> frozenset[str]:
        """The step modules at the head declaring a Carry family member: a class deriving from
        Carry, or from a class another step derives from Carry, as each step's source binds it.
        Read from source, never imported: a step may import a sibling such as Toad, which
        imports the Core under measurement, so importing it judges the head by the sibling."""
        modules = [audit.lexical.ModuleScope(ast.parse(source, path), path)
                   for path, source in self.sources(head, set(self.python_paths(head, str(STEPS))))]
        family = {(Carry.__module__, Carry.__name__)}
        declaring: set[str] = set()
        found = family
        while found:
            discovered = set()
            for module in modules:
                bindings = [audit.lexical.DecoratorBinding.named(owner, name, module)
                            for owner, name in found]
                for node in ast.walk(module.tree):
                    if isinstance(node, ast.ClassDef) and any(
                            binding.marks(base) for base in node.bases for binding in bindings):
                        declaring.add(module.path)
                        discovered.add((self.step_module(module.path), node.name))
            found = discovered - family
            family |= found
        return frozenset(declaring)

    @staticmethod
    def step_module(path: str) -> str:
        """The dotted name a step imports as: STEPS's parent is its import root."""
        return ".".join(Path(path).relative_to(STEPS.parent).with_suffix("").parts)

    def guard_roots(self) -> frozenset[str]:
        declared = Path(inspect.getfile(PlanPhase)).resolve()
        return frozenset({f"{declared.relative_to(REPOSITORY).parts[0]}/"})

    @staticmethod
    @cache
    def reading(path: Path, commit: str) -> PlanReading:
        """The plan phases as the commit declares them, read once per checkout and commit."""
        return PlanReading((), MainTree(
            Repo.of(path), commit, NominalCensus(), history=CheckoutHistory.capture(Checkout(path))))

    def failing_guards(self, commit: str) -> frozenset[type[PlanPhase]]:
        reading = self.reading(self.path, commit)
        return frozenset(phase for phase in PlanPhase.members_with(PlanPhase)
                         if not phase.done(reading))

    def guard_sites(self, head: str, guard: type[PlanPhase]) -> tuple[str, ...]:
        reading = self.reading(self.path, head)
        evidence = guard.phase_evidence()
        return tuple(evidence.sites(reading)) or (reading.describe(evidence),)


@dataclass(frozen=True)
class ClientFileCount(audit.gate.FileCount):
    """Type errors in one stack client file, which the client's own code cannot add: both sides
    check the same client commit."""

    def grew(self, grown: int) -> str:
        return (f"grew {self.text} +{grown}: this change removes or changes an agent_comms name "
                "that client file uses; run mypy on it to see which")


class ClientTypeErrors(audit.gate.Compared[AgentCommsProject]):
    """Mypy errors in each stack client file that imports agent_comms, checked against each
    revision's package. Both sides read the same client commit, so the client's own errors cancel
    and an error the head adds is a name or signature the client uses that the change took away:
    #3110 deleted TurnState.settles as unused while Toad's conversation_turn.py:262 called it, and
    only the running app found it."""

    @staticmethod
    def cut(repo: AgentCommsProject, base: str, head: str,
            side: type[audit.gate.Side]) -> tuple[StackClient, ...]:
        """The clients of the materialized cut that this compared side measures, selected by
        the side each cut declares, so equal base and head revisions still keep two cuts."""
        return tuple(repo.clients.at(repo.path, base, head, CutSide.member_named(side.family_name)))

    @staticmethod
    def selected(client: StackClient) -> list[str]:
        return sorted({entry.path for entry in client.imports
                       if entry.module.partition(".")[0] == PACKAGE})

    @classmethod
    def findings(
        cls, repo: audit.project.Project, ref: str, client: StackClient,
        side: type[audit.gate.Side],
    ) -> tuple[type[audit.gate.Side], tuple[audit.checkers.CheckerSite, ...]]:
        """Mypy resolves the client's other imports from the installed environment, which no
        content key names, so each comparison checks afresh under mypy's own cache."""
        selected = cls.selected(client)
        cache = repo.beside("mypy-clients") / client.name / side.family_name
        with tempfile.TemporaryDirectory(prefix="gate-client-") as scratch:
            repo.extract(ref, Path(scratch), "src")
            revision = Path(scratch, "src")
            # The client checks under its own configuration, from its checkout.
            result = SpawnedProcess.run(
                (sys.executable, "-m", *audit.checkers.TypeErrors.mypy(
                    cache, "--follow-imports=silent", "--ignore-missing-imports", *selected)),
                cwd=client.checkout, timeout=600,
                # A configured plugin is imported as Python, so it needs this cut first on
                # PYTHONPATH; the inherited PYTHONPATH stays after it, because mypy reads installed
                # packages through the interpreter's path too. It must not write bytecode into the
                # materialized client source the next side requires clean. The running runtime
                # would put this checkout's own src first (CheckoutSource), so the environment
                # is kept as given, as integration.py runs a combined checkout's tests.
                runtime=RestoredRuntime(Path(sys.executable)),
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                     "PYTHONPATH": os.pathsep.join(filter(None, (
                         str(revision), *client.import_paths, os.environ.get("PYTHONPATH")))),
                     "MYPYPATH": os.pathsep.join((str(revision), str(client.checkout / "src")))},
            )
        output = cls.checker_output(result, f"{client.name} at {ref}")
        return side, tuple(dataclasses.replace(site, path=f"{client.name}/{site.path}")
                           for site in audit.checkers.TypeErrors.reported(output)
                           if site.path in selected)

    @classmethod
    def parts(cls, repo: AgentCommsProject, base: str, head: str, changed: set[str],
              root: str) -> tuple[Callable[[], object], ...]:
        # Only a change to the package the clients import can change what they see, unless the
        # clients are materialized per side: a companion can change while Core does not.
        if not (repo.clients.requires_clients()
                or any(path.startswith(f"src/{PACKAGE}/") for path in changed)):
            return ()
        return tuple(partial(cls.findings, repo, side.ref(base, head), client, side)
                     for side in audit.gate.Side.sides()
                     for client in cls.cut(repo, base, head, side)
                     if cls.selected(client))

    @classmethod
    def measured(
        cls, found: dict[type[audit.gate.Side], Counter[str]], changed: set[str]
    ) -> list[str]:
        """The client files with an error on either side; changed paths are the package's."""
        return sorted(found[audit.gate.BaseSide].keys() | found[audit.gate.HeadSide].keys())

    @classmethod
    def at(cls, path: str) -> ClientFileCount:
        return ClientFileCount(cls, path)

    @classmethod
    def combine(
        cls,
        results: list[object],
        repo: AgentCommsProject,
        base: str,
        head: str,
        changed: set[str],
        root: str,
    ) -> tuple[audit.gate.Counts, audit.gate.Counts]:
        del repo, base, head, root
        taken = audit.checkers.CheckedRevision.taken(results)
        found = {side: Counter(site.path for site in sites) for side, sites in taken.items()}
        subjects = cls.measured(found, changed)
        return (
            {cls.at(subject): found[audit.gate.BaseSide][subject] for subject in subjects},
            {cls.at(subject): found[audit.gate.HeadSide][subject] for subject in subjects},
        )

    @classmethod
    def grown_sites(
        cls,
        results: list[object],
        delta: audit.gate.Counts,
        changed: audit.repository.ChangedPaths,
    ) -> dict[audit.gate.MeasureCount, list[audit.gate.Site]]:
        taken = audit.checkers.CheckedRevision.taken(results)
        grown: dict[audit.gate.MeasureCount, list[audit.gate.Site]] = {}
        for key, change in delta.items():
            if change > 0 and cls.owns(key) and isinstance(key, audit.gate.FileCount):
                subject = key.path
                left = Counter(
                    site.message
                    for site in taken[audit.gate.BaseSide]
                    if changed.at_head(site.path) == subject
                )
                added: list[audit.gate.Site] = []
                for site in taken[audit.gate.HeadSide]:
                    if site.path == subject:
                        if left[site.message]:
                            left[site.message] -= 1
                        else:
                            added.append(site)
                grown[key] = added
        return grown

