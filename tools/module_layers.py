"""The layer each agent_comms module belongs to, derived from its name and its imports.

Each layer is a class built on the layers it may import, and names its module
prefixes; a module no prefix claims takes the highest layer among the modules it
imports, so it adds no violation of its own. Every import into a layer the
importing layer is not built on is a violation.

The stack (stack/pyproject.toml) declares the client packages installed with Core from
git sources: Toad and Textual import agent_comms modules. Each client is read at its
branch head, so its imports root the reachability like a console script does. Modules
neither reaches are listed as deletion candidates, and a client import naming a module
Core no longer has fails --check, the step the merge queue runs. That step writes this
report to its job summary, so the report always describes the tree it was run on.

The outgoing wire is a client too, of the Core an install upgrades from. The
CrossesRuntimes capability owns every declaration the outgoing runtime decodes.
--base REV checks those contracts in CI; installation also checks the actual installed
Core stamp before maintenance begins.

    python tools/module_layers.py
    python tools/module_layers.py --check [--base REV] [--report FILE]
"""

from __future__ import annotations

import argparse
import ast
import atexit
import inspect
import shutil
import subprocess
import sys
import tempfile
import tomllib
import typing
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from functools import cache, cached_property
from io import StringIO
from pathlib import Path

from metaclass_registry.declared_family import DeclaredFamily
from mypy.config_parser import parse_config_file
from mypy.options import Options
from nominal_refactor_advisor import audit
from python_introspect.nominal.field_codec import boundary_decoder

from agent_comms.installer.commands import InstallCommands
from agent_comms.installer.runtime_record import CorePackage
from agent_comms.installer.runtime_resolution import ProjectMetadata, StackSources
from agent_comms.installer.runtime_wire import ClientImport, CrossesRuntimes
from agent_comms.projects.head_review import BaseSide, HeadSide, IntegrationInput, Side
from agent_comms.projects.repo import Repo
from agent_comms.projects.repository_name import RepositoryName

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "agent_comms"


class Layer(DeclaredFamily):
    """A package of the target structure. Its bases are the layers it may import, and
    its prefixes the module names it owns besides its own name."""

    prefixes: typing.ClassVar[frozenset[str]] = frozenset()

    @classmethod
    def claim(cls, unit: str) -> int:
        """How much of the unit's name this layer claims; the longest claim owns it."""
        head = unit.split(".")[1]
        claims = [len(prefix) for prefix in cls.prefixes if head.startswith(prefix)]
        if head == cls.declared_name:
            claims.append(len(head))
        return max(claims, default=0)

    @classmethod
    def may_import(cls, target: type[Layer]) -> bool:
        return issubclass(cls, target)

    @classmethod
    def on_top(cls) -> bool:
        """Nothing is built on a top layer, so nothing outside it may import it."""
        return not any(
            member is not cls and member.may_import(cls) for member in Layer.members_with(Layer)
        )


class Wire(Layer):
    prefixes = frozenset({"bus_", "wire_", "message_", "delivery_", "private_"})


class Registry(Wire):
    prefixes = frozenset({"registry_", "registration_", "owner_", "thread_", "channel_"})


class Coordination(Registry):
    prefixes = frozenset({"goal_", "attempt_", "coordination_", "wake_"})


class Context(Coordination):
    prefixes = frozenset({"working_", "context_segments", "instructions"})


class Turns(Context):
    prefixes = frozenset({"turn_", "input_", "session_", "selected_"})


class Runtime(Turns):
    prefixes = frozenset({"native_", "pi_", "acp_", "agent_", "runtime_", "_pi_helpers", "cli_bridges"})


class UiModel(Runtime):
    pass


class Cli(Runtime):
    prefixes = frozenset({"cli_", "tool_", "tools"})


class Team(Runtime):
    pass


@dataclass(frozen=True)
class Import(ABC):
    """One import statement inside agent_comms naming another agent_comms module. Its
    class says when the statement runs."""

    source: str
    target: str
    line: int

    loads: typing.ClassVar[bool]
    """Whether loading ``source`` runs it, so loading ``source`` loads ``target``."""

    @classmethod
    def in_function(cls) -> type[Import]:
        """The class of an import written one function deeper."""
        return CallTimeImport


class LoadTimeImport(Import):
    """At module level: it runs when its module loads."""

    loads = True


class CallTimeImport(Import):
    """Inside a function body: it runs when the function is called."""

    loads = False


class CheckerImport(Import):
    """Under ``if TYPE_CHECKING:``: only a type checker reads it."""

    loads = False

    @classmethod
    def in_function(cls) -> type[Import]:
        return cls


class ModuleReferences(ast.NodeVisitor, ABC):
    """Reads a literal import_module call as an import of the module it names."""

    @abstractmethod
    def record(self, node: ast.stmt | ast.expr, name: str) -> None: ...

    def visit_Call(self, node: ast.Call) -> None:
        match node:
            case ast.Call(
                func=ast.Attribute(attr="import_module"), args=[ast.Constant(str() as name), *_]
            ):
                self.record(node, name)
        self.generic_visit(node)


class ImportNames(ModuleReferences):
    """Records each agent_comms module one source file names in an import statement
    or a literal import_module call."""

    def __init__(self, package: Package, module: str, path: Path, found: list[Import]) -> None:
        self.package, self.module, self.found = package, module, found
        # relative imports start at the file's own directory, a package's __init__ included
        self.parent = ".".join(path.parent.relative_to(package.src).parts)
        self.runs: type[Import] = LoadTimeImport

    def record(self, node: ast.stmt | ast.expr, *names: str) -> None:
        for name in names:
            if (target := self.package.resolve(name)) is not None:
                self.found.append(self.runs(self.module, target, node.lineno))

    def visit_within(self, runs: type[Import], nodes: Sequence[ast.AST]) -> None:
        outer, self.runs = self.runs, runs
        for node in nodes:
            self.visit(node)
        self.runs = outer

    def visit_scope(self, node: ast.AST, called: Sequence[ast.AST]) -> None:
        """Decorators, defaults and annotations run where the definition runs; only the
        body runs when the function is called."""
        self.visit_within(
            self.runs,
            [child for child in ast.iter_child_nodes(node) if all(child is not c for c in called)],
        )
        self.visit_within(self.runs.in_function(), called)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.visit_scope(node, node.body)

    # NodeVisitor dispatches on the node's class name; a coroutine's scopes are a function's.
    visit_AsyncFunctionDef = visit_FunctionDef  # noqa: N815

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.visit_scope(node, [node.body])

    def visit_Module(self, node: ast.Module) -> None:
        self.typing = audit.typing_measures.TypingImports.of(node)
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        test = audit.typing_measures.TypingReference(self.typing)
        test.dispatch_sync(node.test)
        if test.is_type_checking:
            self.visit(node.test)
            self.visit_within(CheckerImport, node.body)
            self.visit_within(self.runs, node.orelse)
        else:
            self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.record(node, *(alias.name for alias in node.names))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        parts = self.parent.split(".")
        base = ".".join(parts[: len(parts) - node.level + 1]) if node.level else ""
        stem = ".".join(part for part in (base, node.module or "") if part)
        self.record(node, *(f"{stem}.{alias.name}" for alias in node.names))


class ClientImportNames(ModuleReferences):
    """Records each absolute module one client file imports; the package keeps its own."""

    def __init__(self, client: str, path: str, found: list[ClientImport]) -> None:
        self.client, self.path, self.found = client, path, found

    def record(self, node: ast.stmt | ast.expr, name: str, names: tuple[str, ...] = ()) -> None:
        self.found.append(ClientImport(self.client, self.path, node.lineno, name, names))

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.record(node, alias.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        match node:
            case ast.ImportFrom(module=str(module), level=0, names=[ast.alias(name="*")]):
                self.record(node, module)
            case ast.ImportFrom(module=str(module), level=0):
                self.record(node, module, tuple(alias.name for alias in node.names))


class TopLevelNames(ast.NodeVisitor):
    """The names one module binds at its top level: definitions, assignments and imports,
    including those inside top-level if and try blocks."""

    def __init__(self) -> None:
        self.names: set[str] = set()

    @classmethod
    def of(cls, tree: ast.Module) -> frozenset[str]:
        visitor = cls()
        for statement in tree.body:
            visitor.visit(statement)
        return frozenset(visitor.names)

    def bind(self, target: ast.expr) -> None:
        match target:
            case ast.Name(id=name):
                self.names.add(name)
            case ast.Tuple(elts=elements) | ast.List(elts=elements):
                for element in elements:
                    self.bind(element)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.names.add(node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.names.add(node.name)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names.add(node.name)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self.bind(target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.bind(node.target)

    def visit_TypeAlias(self, node: ast.TypeAlias) -> None:
        self.bind(node.name)

    def visit_Import(self, node: ast.Import) -> None:
        self.names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.names.update(alias.asname or alias.name for alias in node.names)


@dataclass(frozen=True)
class StackClient(StackSources):
    """A package the stack installs from a git source, read from a checkout of it."""

    name: str
    checkout: Path
    compared: tuple[Path, ...] = ()
    dependencies: tuple[Path, ...] = ()

    @cached_property
    @boundary_decoder
    def source_paths(self) -> tuple[str, ...]:
        """The acquired project's declaration owns development import bases.

        Use mypy's native TOML conversion (array or delimited string), not another
        path dialect. An explicit empty override stays empty. Projects without an
        override retain the existing installed-package/src convention.
        """
        options = Options()
        options.mypy_path = ["src", "."]
        errors = StringIO()
        parse_config_file(options, self.source_strict_flags,
                          str(self.checkout / "pyproject.toml"), stderr=errors)
        diagnostics = errors.getvalue()
        if diagnostics:
            raise ValueError(diagnostics)
        return tuple(str((self.checkout / root).resolve()) for root in options.mypy_path)

    @staticmethod
    def source_strict_flags() -> None:
        """Strictness changes no source roots; the checker owns strict type checking."""

    @property
    def import_paths(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.source_paths,
            *(path for checkout in self.dependencies
              for path in StackClient(self.name, checkout).source_paths))))

    def files_importing(self, module: str) -> list[str]:
        """A selected path comes from either cut, but absence on this cut stays absent."""
        clients = (self, *(StackClient(self.name, path) for path in self.compared))
        return sorted({entry.path for client in clients for entry in client.imports
                       if entry.module.partition(".")[0] == module
                       and (self.checkout / entry.path).is_file()})

    @classmethod
    @cache
    def revision(cls, repo: Path, head: str, uv: Path, python: Path) -> tuple[StackClient, ...]:
        """Ordinary local comparisons retain one head-declared main capture for both sides."""
        if not Repo.git(repo, "ls-tree", "--name-only", head, "--", "stack/pyproject.toml"):
            return ()
        into = Path(tempfile.mkdtemp(prefix="debt-ratchet-clients-"))
        atexit.register(shutil.rmtree, into, True)
        (into / "stack").mkdir()
        declared = Repo.git(repo, "show", f"{head}:stack/pyproject.toml")
        (into / "stack/pyproject.toml").write_text(declared)
        with InstallCommands() as commands:
            return cls.fetched(into / "stack", into, uv=uv, python=python, commands=commands)

    @classmethod
    def fetched(cls, stack: Path, into: Path, *, uv: Path, python: Path,
                commands: InstallCommands) -> tuple[StackClient, ...]:
        """Shallow clones of every git source at its declared branch head."""
        clients = []
        for name, (url, branch) in StackClient.sources(stack).items():
            checkout = into / name
            subprocess.run(
                ["git", "clone", "--quiet", "--depth", "1", "--branch", branch, url, str(checkout)],
                check=True,
            )
            metadata = ProjectMetadata.acquire(checkout, uv=uv, python=python,
                                               commands=commands, output=into / "metadata")
            cls.require_package(metadata, name)
            clients.append(cls(name, checkout))
        return tuple(clients)

    @classmethod
    def materialized(cls, stack: Path, directory: Path, side: type[Side],
                     inputs: IntegrationInput,
                     metadata: dict[RepositoryName, ProjectMetadata]) -> tuple[StackClient, ...]:
        """Only this actual cut's declarations, from the already-frozen Git input.

        A package absent on this side is absent here; the comparison owner forms the
        selected-file union across the two returned sets, not a phantom main clone.
        """
        clients = []
        for name, (url, _branch) in cls.sources(stack).items():
            source = inputs.source(Repo.repository_url(url))
            checkout = side.require_materialized(directory, source)
            cls.require_package(metadata[source.repository], name)
            clients.append(cls(name, checkout))
        return tuple(clients)

    @cached_property
    def imports(self) -> tuple[ClientImport, ...]:
        found: list[ClientImport] = []
        for path in sorted(self.checkout.rglob("*.py")):
            relative = str(path.relative_to(self.checkout))
            ClientImportNames(self.name, relative, found).visit(
                ast.parse(path.read_text(), relative)
            )
        return tuple(found)


@dataclass(frozen=True)
class ClientSources(StackSources):
    """The comparison's acquisition policy, passed to every measure before workers fork."""

    def requires_clients(self) -> bool:
        return False

    def at(self, repo: Path, base: str, head: str, side: type[Side]) -> tuple[StackClient, ...]:
        return StackClient.revision(repo, head, self.frontend(), Path(sys.executable))


@dataclass(frozen=True)
class MaterializedClients(ClientSources):
    directory: Path
    inputs: IntegrationInput
    uv: Path
    python: Path
    @classmethod
    def read(cls, directory: Path, *, uv: Path, python: Path) -> MaterializedClients:
        return cls(directory, IntegrationInput.at(directory), uv, python)

    @cached_property
    def environment(self) -> dict[str, str]:
        return self.marker_environment(self.python)

    @cached_property
    def metadata(self) -> dict[type[Side], dict[RepositoryName, ProjectMetadata]]:
        """One acquisition per actual immutable project, shared by all consumers here."""
        _ = self.environment  # Prove the selected interpreter once before using its Python version.
        result: dict[type[Side], dict[RepositoryName, ProjectMetadata]] = {}
        core_source = self.inputs.source(CorePackage.repository)
        # Acquisition owns and retires its runner; the measured value carries no locks or workers.
        with InstallCommands() as commands:
            for side in Side.sides():
                core = side.require_materialized(self.directory, core_source)
                packages = {core_source.repository: CorePackage.distribution,
                            **{Repo.repository_url(url): name
                               for name, (url, branch) in self.sources(core / "stack").items()}}
                projects: dict[RepositoryName, ProjectMetadata] = {}
                for identity in sorted(packages, key=lambda identity: identity.key):
                    source = self.inputs.source(identity)
                    checkout = side.require_materialized(self.directory, source)
                    try:
                        metadata = ProjectMetadata.acquire(checkout, uv=self.uv, python=self.python,
                            commands=commands, output=self.directory / "metadata")
                        self.require_package(metadata, packages[identity])
                        ProjectMetadata.require_python(metadata.python)
                        projects[identity] = metadata
                    finally:
                        side.require_materialized(self.directory, source)
                result[side] = projects
        return result

    def projects(self, side: type[Side]) -> dict[RepositoryName, ProjectMetadata]:
        projects = self.metadata[side]
        for identity in projects:
            side.require_materialized(self.directory, self.inputs.source(identity))
        return projects

    @cached_property
    def cuts(self) -> dict[type[Side], tuple[StackClient, ...]]:
        core_source = self.inputs.source(CorePackage.repository)
        return {side: StackClient.materialized(
                    side.require_materialized(self.directory, core_source) / "stack",
                    self.directory, side, self.inputs, self.projects(side))
                for side in Side.sides()}

    def requires_clients(self) -> bool:
        # A companion can change while the local Core patch is unchanged.
        return True

    def at(self, repo: Path, base: str, head: str, side: type[Side]) -> tuple[StackClient, ...]:
        source = self.inputs.source(Repo.of(repo).github)
        if Repo.git(repo, "rev-parse", base).strip() != source.baseline.commit or (
                Repo.git(repo, "rev-parse", f"{head}^{{tree}}").strip() != source.candidate_tree):
            raise ValueError("Checker Core cuts do not match the materialized source input")
        for cut in Side.sides():
            self.projects(cut)
        cuts = self.cuts
        clients = tuple(client for found in cuts.values() for client in found)
        origins = {member.checkout(self.directory, source.repository): source.repository
                   for member in Side.sides() for source in self.inputs.sources}
        return tuple(replace(client,
                     compared=tuple(peer.checkout for peer in clients
                                    if origins[peer.checkout] == origins[client.checkout]
                                    and peer.checkout != client.checkout),
                     dependencies=tuple(peer.checkout for peer in cuts[side]
                                        if peer.checkout != client.checkout))
                     for client in cuts[side])


class OutgoingWire(StackClient):
    """Every declaration carrying the cross-runtime capability, from its owning registry."""

    @classmethod
    def at(cls) -> OutgoingWire:
        return cls("outgoing wire", Path(inspect.getfile(CrossesRuntimes)).parents[3])

    @cached_property
    def imports(self) -> tuple[ClientImport, ...]:
        return CrossesRuntimes.declarations()


class ImportGraph:
    """The modules reached from some modules through a set of import edges. Importing a
    module imports every package above it first, so those are reached too."""

    def __init__(self, edges: Iterable[Import]) -> None:
        self.targets: dict[str, set[str]] = {}
        for edge in edges:
            self.add(edge.source, (edge.target,))

    def add(self, source: str, targets: Iterable[str]) -> None:
        self.targets.setdefault(source, set()).update(targets)

    def reached(self, starts: Iterable[str]) -> set[str]:
        seen: set[str] = set()
        todo = list(starts)
        while todo:
            module = todo.pop()
            if module in seen:
                continue
            seen.add(module)
            parts = module.split(".")
            todo.extend(".".join(parts[:end]) for end in range(1, len(parts)))
            todo.extend(self.targets.get(module, ()))
        return seen


class Package:
    """The agent_comms source tree: its modules, their imports and their layers."""

    def __init__(self, root: Path, clients: tuple[StackClient, ...] = ()) -> None:
        self.src = root / "src"
        self.pyproject = root / "pyproject.toml"
        self.root = self.src / PACKAGE / "__init__.py"  # read for reachability, never a unit
        self.clients = clients

    def dotted(self, path: Path) -> str:
        return ".".join(path.relative_to(self.src).with_suffix("").parts).removesuffix(
            ".__init__"
        )

    @cached_property
    def files(self) -> dict[str, Path]:
        return {
            self.dotted(path): path
            for path in sorted(set((self.src / PACKAGE).rglob("*.py")) - {self.root})
        }

    @cached_property
    def script_packages(self) -> dict[str, Path]:
        """The modules of every other package a console script starts in, read for
        reachability and never units: their imports of agent_comms run like a script's."""
        roots = {script.partition(".")[0] for script in self.entry_points} - {PACKAGE}
        return {
            self.dotted(path): path
            for root in sorted(roots)
            for path in sorted((self.src / root).rglob("*.py"))
        }

    @cached_property
    def top_level(self) -> tuple[str, ...]:
        """Each top-level module and subpackage: the units the layer map assigns."""
        return tuple(sorted({".".join(name.split(".")[:2]) for name in self.files}))

    @cached_property
    def subpackages(self) -> tuple[str, ...]:
        return tuple(
            unit for unit in self.top_level if self.src.joinpath(*unit.split(".")).is_dir()
        )

    def unit(self, module: str) -> str:
        return ".".join(module.split(".")[:2])

    def resolve(self, name: str) -> str | None:
        """The module an import names, or None when this tree does not provide it."""
        while name and name not in self.modules:
            name = name.rpartition(".")[0]
        return name or None

    @cached_property
    def modules(self) -> dict[str, Path]:
        """Every importable module: the units, the package root and the script packages."""
        return {PACKAGE: self.root, **self.script_packages, **self.files}

    def contains(self, module: str) -> bool:
        """Whether an absolute module name lies inside this package, present or not."""
        return self.src.joinpath(*module.split(".")).is_relative_to(self.root.parent)

    @cached_property
    def imports(self) -> tuple[Import, ...]:
        found: list[Import] = []
        for module, path in self.modules.items():
            ImportNames(self, module, path, found).visit(ast.parse(path.read_text(), str(path)))
        return tuple(sorted(set(found), key=lambda edge: (edge.source, edge.line, edge.target)))

    @cached_property
    def layers(self) -> dict[str, type[Layer]]:
        """Each unit's layer: its longest claim, else the highest layer it imports.

        Highest is by declaration: on the chain that is the inheritance order, and between
        top layers, which import nothing of each other, the later declared one."""
        members = Layer.members_with(Layer)
        position = {layer: index for index, layer in enumerate(members)}
        claimed: dict[str, type[Layer]] = {}
        for unit in self.top_level:
            layer = max(members, key=lambda layer: layer.claim(unit))
            if layer.claim(unit):
                claimed[unit] = layer
        layers = {unit: claimed.get(unit, Wire) for unit in self.top_level}
        changed = True
        while changed:
            changed = False
            for edge in self.unit_imports:
                source, target = self.unit(edge.source), self.unit(edge.target)
                higher = position[layers[target]] > position[layers[source]]
                if source not in claimed and higher:
                    layers[source], changed = layers[target], True
        return layers

    @cached_property
    def unit_imports(self) -> tuple[Import, ...]:
        """Imports between units; the other modules are read for reachability only."""
        return tuple(
            edge for edge in self.imports if edge.source in self.files and edge.target in self.files
        )

    @cached_property
    def violations(self) -> tuple[Import, ...]:
        """Imports into a layer the importing layer is not built on."""
        return tuple(
            edge
            for edge in self.unit_imports
            if not self.layers[self.unit(edge.source)].may_import(
                self.layers[self.unit(edge.target)]
            )
        )

    @cached_property
    def entry_points(self) -> tuple[str, ...]:
        match tomllib.loads(self.pyproject.read_text()):
            case {"project": {"scripts": dict() as scripts}}:
                return tuple(sorted({target.partition(":")[0] for target in scripts.values()}))
        raise ValueError(f"{self.pyproject} declares no [project.scripts] table")

    def provides(self, module: str) -> bool:
        return module in self.modules

    def client_targets(self, entry: ClientImport) -> tuple[str, ...]:
        """The modules one client import loads: a named submodule, else the module itself."""
        if not self.provides(entry.module):
            return ()
        named = tuple(f"{entry.module}.{name}" for name in entry.names)
        return tuple(name for name in named if name in self.files) or (entry.module,)

    @cached_property
    def client_imports(self) -> tuple[ClientImport, ...]:
        return tuple(
            entry
            for client in self.clients
            for entry in client.imports
            if self.contains(entry.module)
        )

    @cached_property
    def missing(self) -> tuple[ClientImport, ...]:
        """Client imports naming an agent_comms module this tree does not have."""
        return tuple(entry for entry in self.client_imports if not self.provides(entry.module))

    def defined_names(self, module: str) -> frozenset[str]:
        """The names a module binds at its top level, re-exports included."""
        path = self.modules[module]
        return TopLevelNames.of(ast.parse(path.read_text(), str(path)))

    @cached_property
    def missing_names(self) -> tuple[tuple[ClientImport, str], ...]:
        """Names a client imports from an existing module that neither defines them nor
        has them as submodules."""
        found = []
        for entry in self.client_imports:
            if not self.provides(entry.module):
                continue
            defined = self.defined_names(entry.module)
            found += [
                (entry, name)
                for name in entry.names
                if name not in defined and f"{entry.module}.{name}" not in self.files
            ]
        return tuple(found)

    @cached_property
    def drifted(self) -> tuple[tuple[ClientImport, str], ...]:
        """Names a client needs that this tree declares differently."""
        sources = {
            module: self.modules[module].read_text()
            for module in dict.fromkeys(entry.module for entry in self.client_imports)
            if self.provides(module)
        }
        return tuple(
            (entry, drift)
            for entry in self.client_imports
            for drift in entry.drift_source(sources.get(entry.module, ""))
        )

    @cached_property
    def client_surface(self) -> dict[str, set[str]]:
        """Each unit a client imports directly, with the clients importing it."""
        surface: dict[str, set[str]] = {}
        for entry in self.client_imports:
            for target in self.client_targets(entry):
                if (unit := self.unit(target)) in self.top_level:
                    surface.setdefault(unit, set()).add(entry.client)
        return dict(sorted(surface.items()))

    @cached_property
    def unreached(self) -> tuple[str, ...]:
        """Units no console script or stack client reaches through static imports,
        package __init__s included."""
        clients = (target for entry in self.client_imports for target in self.client_targets(entry))
        seen = ImportGraph(self.imports).reached([PACKAGE, *self.entry_points, *clients])
        return tuple(unit for unit in self.top_level if not any(self.unit(m) == unit for m in seen))

    def load_graph(self) -> ImportGraph:
        """The imports that run while modules load: a cycle through them deadlocks an import."""
        return ImportGraph(edge for edge in self.imports if edge.loads)

    @staticmethod
    def joined(words: Iterable[str]) -> str:
        """Words as an English list: ``a``, ``a and b``, ``a, b and c``."""
        *rest, last = words
        return f"{', '.join(rest)} and {last}" if rest else last

    def markdown(self) -> str:
        lines = [
            "# Module layers",
            "",
            "Generated by `python tools/module_layers.py` for the tree it ran on.",
            "",
            "Layers in order: "
            + ", ".join(f"`{layer.declared_name}`" for layer in Layer.members_with(Layer))
            + ". Each layer imports only the layers before it; "
            + self.joined(
                f"`{layer.declared_name}`" for layer in Layer.members_with(Layer) if layer.on_top()
            )
            + " sit on top, and nothing outside a top layer imports it. The layer classes in "
            "`tools/module_layers.py` declare the claiming prefixes; a module no prefix "
            "claims takes the highest layer it imports.",
            "",
            f"{len(self.top_level)} top-level units ({len(self.subpackages)} of them subpackages); "
            f"{len(self.violations)} violating imports; {len(self.unreached)} deletion candidates.",
            "",
        ]
        for layer in Layer.members_with(Layer):
            units = [unit for unit in self.top_level if self.layers[unit] is layer]
            lines += [f"## {layer.declared_name} ({len(units)})", ""]
            lines += [f"- `{unit.removeprefix(PACKAGE + '.')}`" for unit in units]
            lines.append("")
        lines += [
            "## Violating imports",
            "",
            "| File:line | Imports | Layer | Into layer |",
            "|---|---|---|---|",
        ]
        for edge in self.violations:
            path = self.files[edge.source].relative_to(self.src.parent)
            source, target = (
                self.layers[self.unit(edge.source)],
                self.layers[self.unit(edge.target)],
            )
            lines.append(
                f"| `{path}:{edge.line}` | `{edge.target}` "
                f"| {source.declared_name} | {target.declared_name} |"
            )
        lines += [
            "",
            "## Stack client imports",
            "",
            "Units the git sources in `stack/pyproject.toml` import directly, read at each "
            "branch head. Deleting one breaks that client; `--check` refuses it.",
            "",
            "| Unit | Imported by |",
            "|---|---|",
        ]
        lines += [
            f"| `{unit.removeprefix(PACKAGE + '.')}` | {', '.join(sorted(clients))} |"
            for unit, clients in self.client_surface.items()
        ]
        lines += [
            "",
            "## Deletion candidates",
            "",
            "No console script in `pyproject.toml` and no stack client reaches these through "
            "static imports or literal `import_module` calls. Prove each unused with an import "
            "hook before deleting it.",
            "",
        ]
        lines += [f"- `{unit.removeprefix(PACKAGE + '.')}`" for unit in self.unreached]
        return "\n".join(lines) + "\n"


def report(package: Package) -> bool:
    """Print what a checked tree lacks for its clients; whether it lacks anything."""
    for entry in package.missing:
        print(f"missing module: {entry}", file=sys.stderr)
    for entry, name in package.missing_names:
        print(f"missing name: {entry} {name}", file=sys.stderr)
    for entry, drift in package.drifted:
        print(f"changed fields: {entry} {drift}", file=sys.stderr)
    print(
        f"{len(package.client_imports)} client imports of {len(package.client_surface)} units; "
        f"{len(package.missing)} name a module this tree lacks, "
        f"{len(package.missing_names)} a name its module does not define, "
        f"{len(package.drifted)} a name it declares differently"
    )
    return bool(package.missing or package.missing_names or package.drifted)


def base_tree(revision: str, into: Path) -> Path:
    """Core's source and project file at ``revision``, the runtime an install upgrades from."""
    into.mkdir()
    archive = subprocess.run(
        ["git", "-C", str(ROOT), "archive", revision, "src", "pyproject.toml"],
        check=True, capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(into)], input=archive, check=True)
    return into


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail when a stack client imports an agent_comms module this tree lacks",
    )
    parser.add_argument(
        "--base",
        metavar="REV",
        help="with --check, also fail when Core at REV lacks an outgoing probe or its fields",
    )
    parser.add_argument(
        "--report", type=Path, help="with --check, also write the layer report to this file"
    )
    parser.add_argument("--ci-inputs", type=Path,
                        help="use the integration entrypoint's already-materialized"
                             " exact source input")
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory() as clones, InstallCommands() as commands:
        if arguments.ci_inputs:
            inputs = IntegrationInput.at(arguments.ci_inputs)
            local = inputs.source(Repo.of(ROOT).github)
            core = HeadSide.require_materialized(arguments.ci_inputs, local)
            resource = MaterializedClients(arguments.ci_inputs, inputs, StackSources.frontend(),
                                           Path(sys.executable))
            package = Package(core, resource.cuts[HeadSide])
            base = BaseSide.require_materialized(arguments.ci_inputs, local)
            if arguments.base and (
                Repo.git(ROOT, "rev-parse", arguments.base).strip() != local.baseline.commit
            ):
                raise ValueError("The outgoing wire must check this input's actual captured base")
        else:
            package = Package(ROOT, StackClient.fetched(ROOT / "stack", Path(clones),
                uv=StackSources.frontend(), python=Path(sys.executable), commands=commands))
            base = Path(clones) / "base"
        if not arguments.check:
            sys.stdout.write(package.markdown())
            return 0
        if arguments.report:
            arguments.report.write_text(package.markdown())
        lacking = report(package)
        if arguments.base:
            if not arguments.ci_inputs:
                base = base_tree(arguments.base, base)
            print(f"outgoing wire against Core at {arguments.base}:")
            lacking = report(Package(base, (OutgoingWire.at(),))) or lacking
        return 1 if lacking else 0


if __name__ == "__main__":
    sys.exit(main())
