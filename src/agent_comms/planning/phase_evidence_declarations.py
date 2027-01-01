from __future__ import annotations

import ast
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from itertools import batched
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, ClassVar, cast

from metaclass_registry.mro_dispatch import MroDispatch, handles

from agent_comms.planning.phase_evidence_ast import (
    Census,
    ClassAnswers,
    ClassChecks,
    Declaration,
    DeclaredFunction,
    MainModule,
    MemberAnswer,
    QualifiedName,
)
from agent_comms.projects.checkouts import Checkout
from agent_comms.projects.commit_graph import CheckoutHistory
from agent_comms.projects.repo import Repo

if TYPE_CHECKING:
    from agent_comms.planning.orders import Todo


class PlanReadingContract(ABC):
    """Contract base for plan_reading."""

    __slots__ = ()
    main: MainTree
    todos: tuple[Todo, ...]

    @abstractmethod
    def holds(self, evidence: PhaseEvidence) -> bool:
        ...

    @abstractmethod
    def prepare(self, evidence: PhaseEvidence) -> None:
        ...

    @abstractmethod
    def read(self, evidence: PhaseEvidence) -> EvidenceRead:
        ...


@dataclass(frozen=True)
class MainTree:
    """One commit of a repository's fetched ``origin/main``, counted with ``census``; evidence
    never reads a worktree."""

    repo: Repo
    commit: str
    census: Census = field(compare=False, repr=False)
    history: CheckoutHistory = field(compare=False, repr=False, kw_only=True)
    branch: ClassVar[str] = "main"
    source: ClassVar[str] = ".py"
    bindings: dict[tuple[tuple[str, ...], str], ModuleBindings] = field(
        default_factory=dict, compare=False, repr=False, kw_only=True,
    )
    facts: dict[str, SourceFacts] = field(
        default_factory=dict, compare=False, repr=False, kw_only=True,
    )

    tree_entries: dict[tuple[str, ...], dict[str, str]] = field(
        default_factory=dict, compare=False, repr=False, kw_only=True,
    )
    selections: dict[tuple[str, ...], tuple[tuple[str, str], ...]] = field(
        default_factory=dict, compare=False, repr=False, kw_only=True,
    )

    def __post_init__(self) -> None:
        self.history.include(self.commit)

    @classmethod
    def of(cls, repo: Repo, census: Census) -> MainTree:
        return cls.from_history(repo, census, CheckoutHistory.capture(Checkout(repo.checkout)))

    @classmethod
    def from_history(cls, repo: Repo, census: Census, history: CheckoutHistory) -> MainTree:
        return cls(repo, history.resolve(f"{repo.remote}/{cls.branch}"), census, history=history)

    def has(self, path: str) -> bool:
        return not self.missing((path,))[0]

    def listed(self, *options: str) -> dict[str, str]:
        """Git's exact tree listing, shared only by readings of this commit."""
        if options not in self.tree_entries:
            self.tree_entries[options] = Repo.tree_objects(
                self.repo.checkout, self.commit, (), *options)
        return self.tree_entries[options]

    @property
    def objects(self) -> dict[str, str]:
        """This tree's membership, including directories, without requiring blob contents."""
        return self.listed("-r", "-t")

    @property
    def files(self) -> dict[str, str]:
        """This tree's blobs, listed once per commit: every module read filters this listing."""
        return self.listed("-r")

    def missing(self, paths: tuple[str, ...]) -> tuple[bool, ...]:
        """Tree membership does not require a present path's promised contents."""
        return tuple(path not in self.objects for path in paths)

    def grep(self, *options: str, pattern: str, paths: tuple[str, ...]) -> list[str]:
        """``git grep -E`` rows of this tree's Python modules, like ``module`` and ``modules``;
        the Markdown beside them quotes code it does not hold.

        A submodule is another repository's tree, regardless of local recurse settings.
        Git pathspecs such as ``:!file`` exclude.
        """
        return [row for row in self.text_grep(*options, pattern=pattern, paths=paths)
                if row.split(":", 2)[1].endswith(self.source)]

    def text_grep(self, *options: str, pattern: str, paths: tuple[str, ...]) -> tuple[str, ...]:
        """Declared text evidence, including documents, from this exact repository tree."""
        return Repo.grep(
            self.repo.checkout,
            "--no-recurse-submodules",
            *options,
            "-E",
            "-e",
            pattern,
            self.commit,
            "--",
            *paths,
        )

    def count(self, pattern: str, paths: tuple[str, ...]) -> int:
        """Matching lines under ``paths``."""
        return sum(
            int(row.rsplit(":", 1)[1]) for row in self.grep("-c", pattern=pattern, paths=paths)
        )

    def matching_lines(self, pattern: str, paths: tuple[str, ...]) -> frozenset[tuple[str, int]]:
        """Each ``(path, line)`` under ``paths`` whose line matches."""
        return frozenset(
            (path, int(line))
            for _, path, line, _ in (
                row.split(":", 3) for row in self.grep("-n", pattern=pattern, paths=paths)
            )
        )

    def module(self, path: str) -> MainModule:
        module, = self.modules((path,))
        return module

    def present_modules(self, paths: tuple[str, ...]) -> Iterator[MainModule]:
        """The parsed modules of the ``paths`` main holds. Plans finish by deleting files, so
        a declared path main no longer holds has no module, and nothing it held is left."""
        missing = self.missing(paths)
        for path, absent in zip(paths, missing, strict=True):
            if not absent:
                yield self.module(path)

    def selected(self, paths: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """The exact Python blobs under the declared paths, in Git's tree order."""
        if paths not in self.selections:
            roots = tuple(path.rstrip("/") for path in paths)
            self.selections[paths] = tuple(
                (blob, name) for name, blob in self.files.items()
                if name.endswith(self.source)
                and any(name == root or name.startswith(f"{root}/") for root in roots))
        return self.selections[paths]

    def modules(self, paths: tuple[str, ...]) -> Iterator[MainModule]:
        """Parse only the requested modules and release each tree after its consumer advances."""
        blobs = self.selected(paths)
        contents = Repo.blobs(self.repo.checkout, *(blob for blob, _ in blobs))
        for (_, name), content in zip(blobs, contents, strict=True):
            source = content.decode()
            yield MainModule(name, source, ast.parse(source, filename=name))

    blob_batch_size: ClassVar[int] = 128

    def module_bindings(self, paths: tuple[str, ...],
                        roots: tuple[str, ...]) -> Iterator[ModuleBindings]:
        """Per-blob declaration facts under their import roots, parsed only as requested."""
        blobs = self.selected(paths)
        self._hydrate_bindings(blobs, roots)
        fresh = tuple((blob, name) for blob, name in blobs
                      if (roots, name) not in self.bindings
                      or not self.bindings[roots, name].retained(self))
        for batch in batched(fresh, self.blob_batch_size):
            contents = Repo.blobs(self.repo.checkout, *(blob for blob, _ in batch))
            for (blob, name), content in zip(batch, contents, strict=True):
                tree = self.parse(name, blob, content)
                key = (roots, name)
                if key not in self.bindings or not self.bindings[key].retained(self):
                    self.bind(roots, name, blob, tree)
        for _, name in blobs:
            yield self.bindings[roots, name]

    shared_roots: ClassVar[tuple[str, ...]] = ("src",)
    """The import roots nearly every evidence reads: one parse records their bindings too."""

    blob_cache_limit: ClassVar[int] = 8192
    _blob_facts: ClassVar[dict[tuple[str, str], SourceFacts]] = {}
    _blob_bindings: ClassVar[dict[tuple[tuple[str, ...], str, str], ModuleBindings]] = {}

    @classmethod
    def _remember_facts(cls, name: str, blob: str, facts: SourceFacts) -> SourceFacts:
        if len(cls._blob_facts) >= cls.blob_cache_limit:
            cls._blob_facts.pop(next(iter(cls._blob_facts)))
        cls._blob_facts[name, blob] = facts
        return facts

    @classmethod
    def _remember_bindings(
        cls, roots: tuple[str, ...], name: str, blob: str, bindings: ModuleBindings
    ) -> ModuleBindings:
        if len(cls._blob_bindings) >= cls.blob_cache_limit:
            cls._blob_bindings.pop(next(iter(cls._blob_bindings)))
        cls._blob_bindings[roots, name, blob] = bindings
        return bindings

    def _hydrate_bindings(self, blobs: tuple[tuple[str, str], ...], roots: tuple[str, ...]) -> None:
        for blob, name in blobs:
            key = (roots, name)
            if (
                (key not in self.bindings or not self.bindings[key].retained(self))
                and (roots, name, blob) in self._blob_bindings
            ):
                self.bindings[key] = self._blob_bindings[roots, name, blob]

    def _hydrate_facts(self, blobs: tuple[tuple[str, str], ...]) -> None:
        for blob, name in blobs:
            if (
                (name not in self.facts or not self.facts[name].retained(self))
                and (name, blob) in self._blob_facts
            ):
                self.facts[name] = self._blob_facts[name, blob]

    def parse(self, name: str, blob: str, content: bytes) -> ast.Module:
        """One parse per blob for every ``src``-wide reader: a blob under the shared roots
        records its source facts and its shared bindings from the same tree, each only
        while not already current."""
        tree = ast.parse(content.decode(), filename=name)
        if any(PurePosixPath(name).is_relative_to(root) for root in self.shared_roots):
            if name not in self.facts or not self.facts[name].retained(self):
                self.facts[name] = self._remember_facts(
                    name, blob, SourceFacts.of(name, blob, tree),
                )
            shared = (self.shared_roots, name)
            if shared not in self.bindings or not self.bindings[shared].retained(self):
                self.bind(self.shared_roots, name, blob, tree)
        return tree

    def bind(self, roots: tuple[str, ...], name: str, blob: str, tree: ast.Module) -> None:
        module, package = DeclaredScopes.dotted(name, roots)
        bindings = ModuleBindings(name, module, package, blob=blob)
        bindings.visit(tree)
        self.bindings[roots, name] = self._remember_bindings(roots, name, blob, bindings)

    def source_facts(self, paths: tuple[str, ...]) -> Iterator[SourceFacts]:
        """Each Python blob's whole-module facts under ``paths``, from one parse per blob that
        every evidence shares: a later tree parses only the blobs it changed."""
        blobs = self.selected(paths)
        self._hydrate_facts(blobs)
        fresh = tuple((blob, name) for blob, name in blobs
                      if name not in self.facts or not self.facts[name].retained(self))
        for batch in batched(fresh, self.blob_batch_size):
            contents = Repo.blobs(self.repo.checkout, *(blob for blob, _ in batch))
            for (blob, name), content in zip(batch, contents, strict=True):
                tree = self.parse(name, blob, content)
                if name not in self.facts or not self.facts[name].retained(self):
                    self.facts[name] = self._remember_facts(
                        name, blob, SourceFacts.of(name, blob, tree)
                    )
        for _, name in blobs:
            yield self.facts[name]

    def following(self, current: MainTree) -> MainTree:
        """Carry only facts whose source blob the next tree still holds; the same commit holds
        every blob, so its facts carry without listing the tree again."""
        if current == self:
            return replace(current, bindings=dict(self.bindings), facts=dict(self.facts),
                           tree_entries=self.tree_entries, selections=self.selections)
        return replace(current, bindings={
            key: bindings for key, bindings in self.bindings.items()
            if bindings.retained(current)
        }, facts={name: facts for name, facts in self.facts.items() if facts.retained(current)})

    def contains(self, sha: str) -> bool:
        return self.history.contains(sha, self.commit)


class EvidenceRead(ABC):
    """What one reading learned of one evidence."""

    @abstractmethod
    def held(self) -> bool: ...

    @abstractmethod
    def describe(self, evidence: PhaseEvidence) -> str: ...

    def retained(self, evidence: PhaseEvidence, previous: MainTree, current: MainTree) -> bool:
        return evidence.retained(previous, current)


class PhaseEvidence(ABC):
    declaration_modules: ClassVar[set[str]] = set()

    def prepare(self, reading: PlanReadingContract) -> None:
        """Most evidence needs only the selected local tree."""

    def recorded(self, reading: PlanReadingContract) -> None:
        reading.read(self)

    def retained(self, previous: MainTree, current: MainTree) -> bool:
        """Main-derived answers remain true of the same immutable tree."""
        return previous == current

    @abstractmethod
    def holds(self, reading: PlanReadingContract) -> bool: ...

    @abstractmethod
    def describe(self) -> str: ...

    def sites(self, reading: PlanReadingContract) -> tuple[str, ...]:
        """Each ``PATH:LINE`` that keeps this evidence from holding; evidence naming no line
        has none, and its description says what is missing."""
        return ()


class MainEvidence(PhaseEvidence):
    """Read the selected immutable main; PlanReading owns the answer's lifetime."""

    def holds(self, reading: PlanReadingContract) -> bool:
        return self.read(reading.main)

    @abstractmethod
    def read(self, main: MainTree) -> bool: ...

    def sites(self, reading: PlanReadingContract) -> tuple[str, ...]:
        return self.located(reading.main)

    def located(self, main: MainTree) -> tuple[str, ...]:
        return ()


class BusStorageAbsent(MainEvidence, ast.NodeVisitor):
    """Read executable bus references, not text describing their deletion."""

    symbols = re.compile(r"WireLog|wire_log|_wire_lock_path|has_private_wire_fields")
    filenames = re.compile(r"bus[.]jsonl|bus_meta[.]json")
    lock_name: ClassVar[str] = "wire"
    path_methods: ClassVar[tuple[str, ...]] = (Path.with_name.__name__, Path.joinpath.__name__)
    found = False

    def read(self, main: MainTree) -> bool:
        return not any(facts.bus_storage for facts in main.source_facts(("src",)))

    def describe(self) -> str:
        return "no known physical bus symbols, file literals or lock paths in Python source on main"

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.found |= bool(self.symbols.fullmatch(node.name))
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.found |= bool(self.symbols.fullmatch(node.name))
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.found |= bool(self.symbols.fullmatch((node.module or "").rpartition(".")[2]))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        self.found |= bool(self.symbols.fullmatch(node.id))

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.found |= bool(self.symbols.fullmatch(node.attr))
        self.generic_visit(node)

    def visit_alias(self, node: ast.alias) -> None:
        self.found |= bool(self.symbols.fullmatch(node.name.rpartition(".")[2]))

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            self.found |= bool(self.filenames.fullmatch(node.value))

    @staticmethod
    def prose(node: ast.Expr) -> bool:
        """A docstring or inert prose cannot open a physical bus."""
        return isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)

    def visit_Expr(self, node: ast.Expr) -> None:
        if not self.prose(node):
            self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        match node:
            case ast.BinOp(op=ast.Div(), right=ast.Constant(value=value)):
                self.found |= value == self.lock_name
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        match node:
            case ast.Call(func=ast.Attribute(attr=method), args=[*_, ast.Constant(value=value)]):
                self.found |= method in self.path_methods and value == self.lock_name
        self.generic_visit(node)


class BusStorageProbe(BusStorageAbsent):
    """One node's bus-storage check, for a walk another visitor drives: it never walks the
    children itself, and a docstring's text stays inert as the full scan leaves it."""

    def __init__(self) -> None:
        self.inert: set[ast.AST] = set()

    def visit(self, node: ast.AST) -> None:
        if node not in self.inert:
            super().visit(node)

    def generic_visit(self, node: ast.AST) -> None:
        """The driving walk reaches the children."""

    def visit_Expr(self, node: ast.Expr) -> None:
        if self.prose(node):
            self.inert.add(node.value)


class SourceScan(ClassChecks):
    """The isinstance and class scan with each node it reaches also probed for bus storage:
    one walk of a module for every fact SourceFacts keeps."""

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path
        self.bus = BusStorageProbe()

    def visit(self, node: ast.AST) -> None:
        self.bus.visit(node)
        super().visit(node)


@dataclass(frozen=True, slots=True)
class SourceFacts:
    """One blob's whole-module facts that ``src``-wide evidence reads, from one parse: no tree
    keeps syntax, and the facts carry to later trees while the path holds this blob."""

    path: str
    blob: str
    bus_storage: bool
    declared: frozenset[str]
    checked: tuple[tuple[int, frozenset[str]], ...]
    classes: tuple[tuple[str, frozenset[str]], ...]

    @classmethod
    def of(cls, path: str, blob: str, tree: ast.Module) -> SourceFacts:
        checks = SourceScan(path)
        checks.visit(tree)
        return cls(path, blob, checks.bus.found, frozenset(checks.declared),
                   tuple((line, named) for _, line, named in checks.checked),
                   tuple(checks.classes))

    def retained(self, main: MainTree) -> bool:
        """These facts remain valid exactly while this path holds their original blob."""
        return main.files.get(self.path) == self.blob

    def owned(self, declared: frozenset[str]) -> tuple[int, ...]:
        """The line of each ``isinstance`` here that names one of the ``declared`` classes."""
        return tuple(line for line, named in self.checked if named & declared)


class RosterValue(MroDispatch):
    """Compact expression facts shared by base-name and roster evidence."""

    def members(self, bindings: ModuleBindings, scopes: DeclaredScopes, before: int) -> int:
        return 0

    def references(self, bindings: ModuleBindings, scopes: DeclaredScopes, before: int) -> int:
        return 0

    def names(self) -> tuple[QualifiedName, ...]:
        return ()

    def attribute(self, member: str) -> RosterValue:
        return RosterValue()

    def called(self) -> RosterValue:
        return RosterValue()

    def spread(self) -> RosterValue:
        return RosterValue()

    @classmethod
    def of(cls, value: ast.expr) -> RosterValue:
        """Decode foreign syntax once through its declared nominal handler."""
        return cast(RosterValue, cls.handler_for(type(value))(value))

    @handles(ast.expr)
    @staticmethod
    def read_other(value: ast.expr) -> RosterValue:
        return RosterValue()

    @handles(ast.Name)
    @staticmethod
    def read_name(value: ast.Name) -> RosterValue:
        return LocalRoster(QualifiedName((value.id,)))

    @handles(ast.Attribute)
    @staticmethod
    def read_attribute(value: ast.Attribute) -> RosterValue:
        return RosterValue.of(value.value).attribute(value.attr)

    @handles(ast.Call)
    @staticmethod
    def read_call(value: ast.Call) -> RosterValue:
        if len(value.args) == 1:
            return RosterValue.of(value.args[0]).called()
        return RosterValue()

    @handles(ast.Tuple, ast.List, ast.Set)
    @staticmethod
    def read_sequence(value: ast.Tuple | ast.List | ast.Set) -> RosterValue:
        return LiteralRoster(tuple(RosterValue.of(element) for element in value.elts))

    @handles(ast.Starred)
    @staticmethod
    def read_spread(value: ast.Starred) -> RosterValue:
        return RosterValue.of(value.value).spread()


@dataclass(frozen=True)
class ReferencedRoster(RosterValue):
    name: QualifiedName

    def names(self) -> tuple[QualifiedName, ...]:
        return (self.name,)

    def references(self, bindings: ModuleBindings, scopes: DeclaredScopes, before: int) -> int:
        return sum(1 for _ in scopes.resolve(bindings.prefix, self.name))

    def attribute(self, member: str) -> RosterValue:
        return ReferencedRoster(self.name.child(member))


class LocalRoster(ReferencedRoster):
    """A bare local name can be spread; an attribute reference cannot."""

    def spread(self) -> RosterValue:
        return SpreadRoster(self.name.name)


@dataclass(frozen=True)
class SpreadRoster(RosterValue):
    local: str

    def references(self, bindings: ModuleBindings, scopes: DeclaredScopes, before: int) -> int:
        return sum(value.members(bindings, scopes, before)
                   for value in bindings.literal(self.local, before))


@dataclass(frozen=True)
class MemberRoster(RosterValue):
    elements: tuple[RosterValue, ...]

    def members(self, bindings: ModuleBindings, scopes: DeclaredScopes, before: int) -> int:
        return sum(element.references(bindings, scopes, before) for element in self.elements)


class LiteralRoster(MemberRoster):
    """Only a literal collection, not an already-called one, is a call's admitted argument."""

    def called(self) -> RosterValue:
        return MemberRoster(self.elements)


@dataclass(frozen=True, slots=True)
class BodyAssignment:
    line: int
    targets: tuple[str, ...]
    value: RosterValue

    @classmethod
    def of(cls, statement: ast.stmt) -> Iterator[BodyAssignment]:
        match statement:
            case ast.Assign(targets=targets, value=value):
                yield cls(statement.lineno, tuple(ast.unparse(target) for target in targets),
                          RosterValue.of(value))
            case ast.AnnAssign(target=target, value=ast.expr() as value):
                yield cls(statement.lineno, (ast.unparse(target),), RosterValue.of(value))


@dataclass(frozen=True, slots=True)
class DeclaredClass(Declaration):
    name: str
    bases: tuple[QualifiedName, ...]
    body_lines: tuple[int, ...]
    answers: Mapping[str, MemberAnswer] = field(compare=False, hash=False)
    assignments: tuple[BodyAssignment, ...] = field(compare=False, hash=False)

    @classmethod
    def of(cls, path: str, node: ast.ClassDef) -> DeclaredClass:
        return cls(path, node.name,
                   tuple(name for base in node.bases for name in RosterValue.of(base).names()),
                   tuple(statement.lineno for statement in node.body),
                   ClassAnswers.of(node, frozenset()),
                   tuple(bound for statement in node.body
                         for bound in BodyAssignment.of(statement)))


class ClassDeclarations(ast.NodeVisitor, MroDispatch):
    """Each class and function a body declares, nested classes and methods under their outer
    class's name. A function body runs later, so nothing in it is declared at import."""

    def __init__(self, classes: dict[QualifiedName, DeclaredClass],
                 functions: dict[QualifiedName, DeclaredFunction],
                 path: str, prefix: QualifiedName) -> None:
        self.classes = classes
        self.functions = functions
        self.path = path
        self.prefix = prefix

    def visit(self, node: ast.AST) -> None:
        self.handler_for(type(node))(self, node)

    @handles(ast.AST)
    def visit_node(self, node: ast.AST) -> None:
        super().visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualified = self.prefix.child(node.name)
        self.classes[qualified] = DeclaredClass.of(self.path, node)
        ClassDeclarations(self.classes, self.functions, self.path, qualified).generic_visit(node)

    @handles(ast.FunctionDef, ast.AsyncFunctionDef)
    def declare_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Both function forms defer their executable body until called."""
        self.functions[self.prefix.child(node.name)] = DeclaredFunction(self.path, node.lineno)


class ModuleBindings(ClassDeclarations):
    """What one module's top level binds, under ``if`` and ``try`` too: its classes, its
    imports and the values it assigns names."""

    def __init__(self, path: str, module: QualifiedName, package: QualifiedName,
                 *, blob: str) -> None:
        super().__init__({}, {}, path, module)
        self.blob = blob
        self.anchors = (QualifiedName(()), *package.ancestors())
        self.bound: dict[str, QualifiedName] = {}
        self.assigned: dict[str, list[BodyAssignment]] = {}
        self.assignments: list[BodyAssignment] = []

    def retained(self, main: MainTree) -> bool:
        """These facts remain valid exactly while this path holds their original blob."""
        return main.files.get(self.path) == self.blob

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.bound[node.name] = self.prefix.child(node.name)
        super().visit_ClassDef(node)

    def visit_Import(self, node: ast.Import) -> None:
        """``import a.b`` binds ``a``; ``import a.b as c`` binds ``c`` to ``a.b``."""
        for alias in node.names:
            imported = QualifiedName.of(alias.name)
            self.bound[alias.asname or imported.parts[0]] = (
                imported if alias.asname else QualifiedName(imported.parts[:1])
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """A relative import climbs from this module's package, one level per dot."""
        origin = self.anchors[node.level].joined(QualifiedName.of(node.module or ""))
        for alias in node.names:
            self.bound[alias.asname or alias.name] = origin.child(alias.name)

    @handles(ast.Assign, ast.AnnAssign)
    def record_assignments(self, node: ast.Assign | ast.AnnAssign) -> None:
        for assignment in BodyAssignment.of(node):
            self.assignments.append(assignment)
            for target in assignment.targets:
                self.assigned.setdefault(target, []).append(assignment)

    def reach(self, local: str) -> Iterator[QualifiedName]:
        """What this module's top level binds ``local`` to, if it binds it."""
        if local in self.bound:
            yield self.bound[local]

    def literal(self, local: str, before: int) -> Iterator[RosterValue]:
        """The last value this module's top level assigns ``local`` before line ``before``."""
        yield from [assignment.value for assignment in self.assigned.get(local, [])
                    if assignment.line < before][-1:]


class DeclaredScopes:
    """The modules under ``paths`` on main, each resolving a name only through what its own top
    level binds. A class is found by its qualified name, the way Python imports it, never by
    its bare spelling in some other module; a name its module never binds reaches nothing."""

    @classmethod
    def of(cls, main: MainTree, paths: tuple[str, ...]) -> DeclaredScopes:
        """Resolve this tree from its compact blob facts; no global tree or scope lifetime."""
        return cls(main, paths)

    def __init__(self, main: MainTree, paths: tuple[str, ...]) -> None:
        self.classes: dict[QualifiedName, DeclaredClass] = {}
        self.functions: dict[QualifiedName, DeclaredFunction] = {}
        self.modules: dict[QualifiedName, ModuleBindings] = {}
        self.module_of: dict[str, QualifiedName] = {}
        for bindings in main.module_bindings(paths, paths):
            self.modules[bindings.prefix] = bindings
            self.classes.update(bindings.classes)
            self.functions.update(bindings.functions)
            self.module_of[bindings.path] = bindings.prefix

    @staticmethod
    def dotted(path: str, roots: tuple[str, ...]) -> tuple[QualifiedName, QualifiedName]:
        """The module's import name below the root that holds it, and its package; a package's
        ``__init__`` is the package itself."""
        root = next(root for root in roots if PurePosixPath(path).is_relative_to(root))
        relative = PurePosixPath(path).relative_to(root)
        package = QualifiedName(relative.parent.parts)
        return package.joined(QualifiedName.of(relative.stem.removeprefix("__init__"))), package

    def qualify(self, module: QualifiedName, expression: QualifiedName) -> Iterator[QualifiedName]:
        """Resolve the decoded local name through this module's actual top-level bindings."""
        local, *members = expression.parts
        yield from (owner.joined(QualifiedName(tuple(members)))
                    for owner in self.modules[module].reach(local))

    def declared(
        self, qualified: QualifiedName, seen: frozenset[QualifiedName] = frozenset()
    ) -> Iterator[DeclaredClass]:
        """The class a qualified name reaches, following a module's re-export of an import."""
        if qualified in self.classes:
            yield self.classes[qualified]
        elif qualified.parent in self.modules:
            for target in self.modules[qualified.parent].reach(qualified.name):
                if target not in seen:
                    yield from self.declared(target, seen | {qualified})

    def resolve(self, module: QualifiedName, expression: QualifiedName) -> Iterator[DeclaredClass]:
        for qualified in self.qualify(module, expression):
            yield from self.declared(qualified)

    def parents(self, declared: DeclaredClass) -> Iterator[DeclaredClass]:
        """Each direct base declared under the roots, read through its module's bindings."""
        for base in declared.bases:
            for parent in self.resolve(self.module_of[declared.path], base):
                if parent != declared:
                    yield parent

    def lineage(self, declared: DeclaredClass) -> frozenset[DeclaredClass]:
        """The class and every class its bases reach under the roots."""
        found = {declared}
        pending = [declared]
        while pending:
            for parent in self.parents(pending.pop()):
                if parent not in found:
                    found.add(parent)
                    pending.append(parent)
        return frozenset(found)
