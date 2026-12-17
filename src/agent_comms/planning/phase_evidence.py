"""What proves a plan phase done: facts on its repository's fetched ``origin/main``, and for
the merge gate the repository's own GitHub rules.

Task acceptance never proves a phase. Each phase declares the evidence its plan's
"Done means" names, and ``PlanPhase.done`` reads only that evidence. Evidence that reads
only main is retained by the heartbeat with that commit; a pass with unmoved main
reuses those answers. Forge evidence declares its independent per-pass lifetime.
"""

from __future__ import annotations

import ast
import re
from abc import abstractmethod
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import ClassVar, get_args, get_origin

from metaclass_registry.declared_family import DeclaredFamily
from nominal_refactor_advisor import audit
from nominal_refactor_advisor.ast_tools import ParsedModule
from nominal_refactor_advisor.audit.findings import GodFunction
from nominal_refactor_advisor.audit.source_measures import ForeignAbsenceProbe

from agent_comms.nominal.field_codec import FieldCodec
from agent_comms.planning.phase_evidence_ast import (
    Census,
    Declaration,
    ErasedBody,
    MainModule,
    NamedFunctions,
    QualifiedName,
    classes_of,
)
from agent_comms.planning.phase_evidence_declarations import (
    ClassDeclarations,
    DeclaredClass,
    DeclaredScopes,
    EvidenceRead,
    MainEvidence,
    MainTree,
    PhaseEvidence,
    PlanReadingContract,
)
from agent_comms.projects.repo import Repo


@dataclass(frozen=True)
class NominalCensus(Census):
    def god_function(self, module: MainModule,
                     function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        parsed = ParsedModule(path=Path(module.file_path), module_name=module.file_path,
                              module=module.module, source=module.source)
        return any(GodFunction.from_node(function, parsed))

    def absence_probes(self, node: ast.AST) -> int:
        return ForeignAbsenceProbe.occurrences(node)

    def audit_package(self) -> Path:
        return Path(audit.__path__[0])


@dataclass(frozen=True)
class EvidenceFound(EvidenceRead):
    holds: bool

    def held(self) -> bool:
        return self.holds

    def describe(self, evidence: PhaseEvidence) -> str:
        return evidence.describe()


@dataclass(frozen=True)
class EvidenceUnread(EvidenceRead):
    """The source could not be read: not done, and the description says why."""

    reason: str

    def held(self) -> bool:
        return False

    def describe(self, evidence: PhaseEvidence) -> str:
        return f"unknown ({self.reason}): {evidence.describe()}"

    def retained(self, evidence: PhaseEvidence, previous: MainTree, current: MainTree) -> bool:
        """A source recovering from failure does not require a new main commit."""
        return False


@dataclass(frozen=True)
class CommitMerged(MainEvidence):
    sha: str

    def prepare(self, reading: PlanReadingContract) -> None:
        Repo.require_commits(reading.main.repo.checkout, reading.main.repo.remote,
                             self.sha, reading.main.commit)
        reading.main.history.include(self.sha, reading.main.commit)

    def read(self, main: MainTree) -> bool:
        return main.contains(self.sha)

    def describe(self) -> str:
        return f"{self.sha} on main"


@dataclass(frozen=True)
class PathsAbsent(MainEvidence):
    paths: tuple[str, ...]

    def read(self, main: MainTree) -> bool:
        return not any(main.has(path) for path in self.paths)

    def describe(self) -> str:
        return "absent from main: " + ", ".join(self.paths)


@dataclass(frozen=True)
class PatternEvidence(MainEvidence):
    """A ``git grep -E`` count on main, judged by the member."""

    declaration_modules: ClassVar[set[str]] = set()
    pattern: str
    paths: tuple[str, ...] = ("src",)

    def read(self, main: MainTree) -> bool:
        return self.satisfied(main.count(self.pattern, self.searched(main)))

    def searched(self, main: MainTree) -> tuple[str, ...]:
        """``paths`` without the phase declarations, which spell every pattern they ban."""
        exclusions = tuple(
            f":!{main.repo.module_file(module).as_posix()}"
            for module in sorted(self.declaration_modules)
        )
        return (*self.paths, *exclusions)

    @abstractmethod
    def satisfied(self, count: int) -> bool: ...


@dataclass(frozen=True)
class PatternAbsent(PatternEvidence):
    def located(self, main: MainTree) -> tuple[str, ...]:
        return tuple(f"{path}:{line}" for path, line in
                     sorted(main.matching_lines(self.pattern, self.searched(main))))

    def satisfied(self, count: int) -> bool:
        return count == 0

    def describe(self) -> str:
        return f"no {self.pattern!r} in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class PatternPresent(PatternEvidence):
    def satisfied(self, count: int) -> bool:
        return count > 0

    def describe(self) -> str:
        return f"{self.pattern!r} in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class AuditPatternPresent(PatternPresent):
    """A pattern in the audit package of the installed NominalRefactorAdvisor: code this
    repository runs from that repository, which main's lock pins by commit."""

    def read(self, main: MainTree) -> bool:
        package = main.census.audit_package()
        found = re.compile(self.pattern, re.MULTILINE)
        return self.satisfied(sum(len(found.findall(module.read_text(encoding="utf-8")))
                                  for module in package.rglob("*.py")))

    def describe(self) -> str:
        return f"{self.pattern!r} in the installed NominalRefactorAdvisor audit package"


@dataclass(frozen=True)
class DocumentPatternPresent(PatternPresent):
    """A recorded document fact, rather than executable Python source."""

    def read(self, main: MainTree) -> bool:
        return bool(main.text_grep("-l", pattern=self.pattern, paths=self.searched(main)))


@dataclass(frozen=True)
class AllEvidence(PhaseEvidence):
    parts: tuple[PhaseEvidence, ...]

    def prepare(self, reading: PlanReadingContract) -> None:
        for part in self.parts:
            reading.prepare(part)

    def recorded(self, reading: PlanReadingContract) -> None:
        for part in self.parts:
            part.recorded(reading)
        super().recorded(reading)

    def retained(self, previous: MainTree, current: MainTree) -> bool:
        # Derive from this pass's parts, including a source that recovered from failure.
        return False

    def holds(self, reading: PlanReadingContract) -> bool:
        return all(reading.holds(part) for part in self.parts)

    def sites(self, reading: PlanReadingContract) -> tuple[str, ...]:
        return tuple(site for part in self.parts if not reading.holds(part)
                     for site in part.sites(reading))

    def describe(self) -> str:
        return "; ".join(part.describe() for part in self.parts)


@dataclass(frozen=True)
class ParityEvidence(AllEvidence):
    """Native owners supply the facts; the historical comparison matrix cannot overrule them."""


@dataclass(frozen=True)
class NoExactCopies(MainEvidence):
    """No two functions named one of ``names`` across ``paths`` share one erased body."""

    names: tuple[str, ...]
    paths: tuple[str, ...]

    def read(self, main: MainTree) -> bool:
        shapes = [
            ErasedBody.of(function)
            for module in main.present_modules(self.paths)
            for function in NamedFunctions.of(self.names, module.module)
        ]
        return len(shapes) == len(set(shapes))

    def describe(self) -> str:
        return f"no exact copies of {'/'.join(self.names)} in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class NoGodFunction(MainEvidence):
    """The census finds no god function named ``name`` in ``path``."""

    path: str
    name: str

    def read(self, main: MainTree) -> bool:
        return not any(
            main.census.god_function(module, function)
            for module in main.present_modules((self.path,))
            for function in NamedFunctions.of((self.name,), module.module)
        )

    def describe(self) -> str:
        return f"no god function {self.name} in {self.path} on main"


@dataclass(frozen=True)
class NoAbsenceProbes(MainEvidence):
    """The census's foreign absence probe (IDEN-3) counts zero in ``paths``; a plain optional
    value with no behaviour stays ``None``."""

    paths: tuple[str, ...]

    def read(self, main: MainTree) -> bool:
        """Every node is offered to the probe, whose own pattern decides what it counts."""
        return not any(
            main.census.absence_probes(node)
            for module in main.present_modules(self.paths)
            for node in ast.walk(module.module)
        )

    def describe(self) -> str:
        return f"no foreign absence probes in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class ClassFlagsAbsent(MainEvidence):
    """No line matching ``pattern`` in ``paths`` is a statement of a class body. A function's
    local or a dataclass field default of the same name is not a declared flag."""

    pattern: str
    paths: tuple[str, ...] = ("src",)
    owners: tuple[QualifiedName, ...] = ()

    def read(self, main: MainTree) -> bool:
        matched = main.matching_lines(self.pattern, self.paths)
        if self.owners:
            scopes = DeclaredScopes.of(main, self.paths)
            statements = (
                (declared.path, line)
                for owner in self.owners
                for declared in scopes.declared(owner)
                for line in declared.body_lines
            )
        else:
            statements = (
                (path, statement.lineno)
                for path in {path for path, _ in matched}
                for declared in classes_of((main.module(path).module,))
                for statement in declared.body
            )
        return not any(statement in matched for statement in statements)

    def describe(self) -> str:
        owners = f" of {', '.join(str(owner) for owner in self.owners)}" if self.owners else ""
        return f"no class body line {self.pattern!r}{owners} in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class OwnClassChecksAbsent(MainEvidence):
    """No ``isinstance`` in ``src`` names a class that ``src`` declares; checks against AST,
    typing and SDK types stay."""

    def read(self, main: MainTree) -> bool:
        return not self.located(main)

    def located(self, main: MainTree) -> tuple[str, ...]:
        """The path and line of each check naming a class ``src`` declares."""
        facts = tuple(main.source_facts(("src",)))
        declared = frozenset().union(*(module.declared for module in facts))
        return tuple(f"{module.path}:{line}" for module in facts
                     for line in module.owned(declared))

    def describe(self) -> str:
        return "no isinstance against a class declared in src on main"


@dataclass(frozen=True)
class ParentsShared(MainEvidence):
    """Every named class, and every class declared in ``paths``, is a direct base of at least
    two classes in ``src``: a capability or mixin left with one member is folded back.

    ``names`` accepts classes or strings: a class's ``__name__`` is read once."""

    names: tuple[str | type, ...] = ()
    paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        resolved = tuple(n.__name__ if isinstance(n, type) else n for n in self.names)
        if resolved != self.names:
            object.__setattr__(self, "names", resolved)

    def read(self, main: MainTree) -> bool:
        declared = {*self.names, *(name for module in main.source_facts(self.paths)
                                   for name, _ in module.classes)}
        members = Counter(base for module in main.source_facts(("src",))
                          for _, bases in module.classes for base in bases & declared)
        return all(members[name] >= 2 for name in declared)

    def describe(self) -> str:
        named = [*self.names, *self.paths]
        return "two members each for " + " ".join(named) + " on main"


@dataclass(frozen=True)
class DeclarationEvidence(MainEvidence, DeclaredFamily, affix="Declared"):
    """Whether ``paths`` on main declare a member's kind of declaration called ``name``, read
    from the walk of their import roots; each member's declared name is the kind it reads.

    ``name`` accepts a class or a string. Pass the class when it already exists
    on main; its ``__name__`` is read once at construction, so the identity is
    nominal and a rename is one edit. Pass a string only when the class is a
    future target that the phase's work has not written yet."""

    name: str | type
    paths: tuple[str, ...] = ("src",)

    def __post_init__(self) -> None:
        if isinstance(self.name, type):
            object.__setattr__(self, "name", self.name.__name__)

    def read(self, main: MainTree) -> bool:
        roots = tuple(dict.fromkeys(PurePosixPath(path).parts[0] for path in self.paths))
        return any(
            qualified.name == self.name and declared.under(self.paths)
            for bindings in main.module_bindings(self.candidates(main), roots)
            for qualified, declared in self.declarations(bindings).items()
        )

    def candidates(self, main: MainTree) -> tuple[str, ...]:
        """The modules under ``paths`` whose text holds ``name`` as a word: a module that
        declares it must spell it, so one ``git grep`` at main's commit spares parsing the
        rest (589 test modules, to find one test function)."""
        return tuple(row.split(":", 1)[1] for row in main.grep(
            "-l", "-w", pattern=re.escape(self.name), paths=self.paths))

    @abstractmethod
    def declarations(self, scopes: ClassDeclarations) -> Mapping[QualifiedName, Declaration]: ...

    def describe(self) -> str:
        return f"{self.declared_name} {self.name} declared in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class ClassDeclared(DeclarationEvidence):
    """A class ``name`` declared under ``paths``."""

    def declarations(self, scopes: ClassDeclarations) -> Mapping[QualifiedName, Declaration]:
        return scopes.classes


@dataclass(frozen=True)
class FunctionDeclared(DeclarationEvidence):
    """A function or method ``name`` declared under ``paths``."""

    def declarations(self, scopes: ClassDeclarations) -> Mapping[QualifiedName, Declaration]:
        return scopes.functions


@dataclass(frozen=True)
class RestatedMembersAbsent(MainEvidence):
    """No class in ``paths`` restates a member its direct base in ``paths`` declares: a method
    or class attribute equal to the base's, or a field equal to the base's when both are
    dataclasses, so the field is already inherited."""

    paths: tuple[str, ...] = ("src",)
    per_class: ClassVar[frozenset[str]] = frozenset({"__slots__"})
    """Names ``type`` reads from each class's own namespace, never through its bases."""

    def read(self, main: MainTree) -> bool:
        return not any(self.restatements(main))

    def located(self, main: MainTree) -> tuple[str, ...]:
        return tuple(self.restatements(main))

    def restatements(self, main: MainTree) -> Iterator[str]:
        """Each restated member, as ``PATH:LINE Class.member``."""
        scopes = DeclaredScopes.of(main, self.paths)
        for declared in scopes.classes.values():
            for parent in scopes.parents(declared):
                inherited = parent.answers
                for name, member in declared.answers.items():
                    if (name not in self.per_class and name in inherited
                            and inherited[name].shape == member.shape):
                        restated = QualifiedName((declared.name, name))
                        yield f"{declared.path}:{member.line} {restated}"

    def describe(self) -> str:
        return f"no member restating its base's in {' '.join(self.paths)} on main"


@dataclass(frozen=True)
class ClassRostersAbsent(MainEvidence):
    """No module or class body in ``paths`` binds a literal collection naming two or more
    classes ``paths`` declares, builtins beside them or not, ``*NAME`` read through the
    module's own bindings: a family's members derive from its registry and their order from
    its declarations. A class attribute a ``families`` member declares as a tuple of its own
    classes, as ``PlanPhase.after``, is a dependency between members, not a roster."""

    paths: tuple[str, ...] = ("src",)
    families: tuple[type, ...] = ()

    def read(self, main: MainTree) -> bool:
        return not any(self.rosters(main))

    def located(self, main: MainTree) -> tuple[str, ...]:
        return tuple(self.rosters(main))

    def relations(self, scopes: DeclaredScopes) -> dict[DeclaredClass, frozenset[str]]:
        """Each family's declaration under the roots, found by its qualified name, with the class
        attributes it declares as a tuple of its own classes."""
        return {
            declared: frozenset(
                name
                for name, hint in FieldCodec._types(family).items()
                if get_origin(hint) is ClassVar
                and get_args(hint) == (tuple[type[family], ...],)  # type: ignore[valid-type]
            )
            for family in self.families
            for declared in scopes.declared(QualifiedName.of_class(family))
        }

    @staticmethod
    def related(
        scopes: DeclaredScopes,
        relations: dict[DeclaredClass, frozenset[str]],
        declared: DeclaredClass,
    ) -> frozenset[str]:
        """The relations of every family the class descends from; any other class's ``after``
        is a roster like any other."""
        lineage = scopes.lineage(declared)
        return frozenset[str]().union(
            *(names for family, names in relations.items() if family in lineage)
        )

    def rosters(self, main: MainTree) -> Iterator[str]:
        """Each roster, as ``PATH:LINE NAME``."""
        scopes = DeclaredScopes.of(main, self.paths)
        relations = self.relations(scopes)
        for bindings in scopes.modules.values():
            bodies = (
                (QualifiedName(()), frozenset[str](), tuple(bindings.assignments)),
                *(
                    (
                        QualifiedName((declared.name,)),
                        self.related(scopes, relations, declared),
                        declared.assignments,
                    )
                    for declared in scopes.classes.values()
                    if declared.path == bindings.path
                ),
            )
            found = sorted(
                (statement.line, str(owner.child(target)))
                for owner, related, body in bodies
                for statement in body
                if len(statement.targets) == 1
                for target in statement.targets
                if target not in related
                and statement.value.members(bindings, scopes, statement.line) >= 2
            )
            yield from (f"{bindings.path}:{line} {target}" for line, target in found)

    def describe(self) -> str:
        return f"no literal roster of declared classes in {' '.join(self.paths)} on main"
