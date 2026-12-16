from __future__ import annotations

import ast
import copy
import hashlib
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath



def capture_names(
    node: ast.ExceptHandler | ast.MatchAs | ast.MatchStar | ast.MatchMapping,
) -> tuple[str, ...]:
    """The name a handler or capture pattern binds itself: none for `_` or bare."""

    match node:
        case (
            ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            return (name,)
    return ()


def variadic_parameters(arguments: ast.arguments) -> tuple[ast.arg, ...]:
    """The `*args` and `**kwargs` parameters a signature declares, in that order."""

    match arguments:
        case ast.arguments(vararg=ast.arg() as vararg, kwarg=ast.arg() as kwarg):
            return (vararg, kwarg)
        case ast.arguments(vararg=ast.arg() as only) | ast.arguments(
            kwarg=ast.arg() as only
        ):
            return (only,)
    return ()


@dataclass(frozen=True)
class MainModule:
    """One transient Python module of main; retained evidence never owns its syntax."""

    file_path: str
    source: str
    module: ast.Module


class Census(ABC):
    """The installed NominalRefactorAdvisor's census, as evidence counts with it. Its
    implementation owns the advisor, so declaring evidence never loads the advisor; only a
    tree read for a plan carries one."""

    @abstractmethod
    def god_function(self, module: MainModule,
                     function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool: ...

    @abstractmethod
    def absence_probes(self, node: ast.AST) -> int: ...

    @abstractmethod
    def audit_package(self) -> Path: ...


class UnreadableEvidenceError(Exception):
    """The evidence's source could not be read this pass; the phase is unknown, not failed."""


class ErasedBody(ast.NodeTransformer):
    """A function's shape with identifiers, literals and attribute names erased, as the
    duplicate scan compared them."""

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.copy_location(ast.Name("_", node.ctx), node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        return ast.copy_location(ast.arg("_"), node)

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        return ast.copy_location(ast.Attribute(node.value, "_", node.ctx), node)

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        return ast.copy_location(ast.Constant(None), node)

    @classmethod
    def of(cls, function: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        erased = cls().visit(copy.deepcopy(function))
        return ast.dump(erased.args) + ast.dump(ast.Module(erased.body, []))


class NamedFunctions(ast.NodeVisitor):
    """The functions and coroutines, nested ones included, named one of ``names``."""

    def __init__(self, names: tuple[str, ...]) -> None:
        self.names = names
        self.found: list[ast.FunctionDef | ast.AsyncFunctionDef] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.collect(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.collect(node)

    def collect(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if node.name in self.names:
            self.found.append(node)
        self.generic_visit(node)

    @classmethod
    def of(
        cls, names: tuple[str, ...], tree: ast.AST
    ) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
        functions = cls(names)
        functions.visit(tree)
        return functions.found


class Classes:
    """Every class statement in the given trees, nested ones included."""

    @staticmethod
    def of(trees: Iterable[ast.AST]) -> Iterator[ast.ClassDef]:
        return (node for tree in trees for node in ast.walk(tree) if isinstance(node, ast.ClassDef))


class NamedClasses(ast.NodeVisitor):
    """The classes a base list or an ``isinstance`` target names, each by its last dotted part.
    A subscripted or computed base names none."""

    def __init__(self) -> None:
        self.names: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        self.names.add(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.names.add(node.attr)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        """``Generic[T]`` names no class of ``src``."""

    def visit_Call(self, node: ast.Call) -> None:
        """A base computed by a call names no class."""

    @classmethod
    def of(cls, nodes: Iterable[ast.expr]) -> set[str]:
        named = cls()
        for node in nodes:
            named.visit(node)
        return named.names


class ScopeBindings(ast.NodeVisitor):
    """Names bound by one lexical scope, without borrowing a nested scope's locals."""

    def __init__(self) -> None:
        self.names: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.names.add(node.id)

    def visit_arg(self, node: ast.arg) -> None:
        self.names.add(node.arg)

    def visit_alias(self, node: ast.alias) -> None:
        self.names.add(node.asname or node.name.split(".")[0])

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.names.add(node.name)
        for value in (*node.decorator_list, *node.args.defaults,
                      *(default for default in node.args.kw_defaults if default is not None)):
            self.visit(value)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.names.add(node.name)
        for value in (*node.decorator_list, *node.bases, *node.keywords):
            self.visit(value)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        """A lambda's locals do not bind names in its enclosing scope."""

    def _visit_capture(self, node: ast.ExceptHandler | ast.MatchAs | ast.MatchMapping) -> None:
        self.names.update(capture_names(node))
        self.generic_visit(node)

    visit_ExceptHandler = visit_MatchAs = visit_MatchMapping = _visit_capture

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        self.names.update(capture_names(node))

    def _visit_names(self, node: ast.Global | ast.Nonlocal) -> None:
        self.names.update(node.names)

    visit_Global = visit_Nonlocal = _visit_names

    @classmethod
    def of(cls, nodes: Iterable[ast.AST]) -> set[str]:
        bindings = cls()
        for node in nodes:
            bindings.visit(node)
        return bindings.names


class ClassChecks(ast.NodeVisitor):
    """The classes the visited modules declare and the classes their ``isinstance`` calls
    name."""

    def __init__(self) -> None:
        self.declared: set[str] = set()
        self.classes: list[tuple[str, frozenset[str]]] = []
        self.path = ""
        self.checked: list[tuple[str, int, frozenset[str]]] = []
        self._scopes: list[set[str]] = []
        self._class_statements: set[ast.stmt] = set()
        self._comparison_guards: set[ast.Call] = set()

    def visit_Module(self, node: ast.Module) -> None:
        self._scopes.append(ScopeBindings.of(node.body))
        try:
            self.generic_visit(node)
        finally:
            self._scopes.pop()
            self._class_statements.clear()
            self._comparison_guards.clear()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.declared.add(node.name)
        self.classes.append((node.name, frozenset(NamedClasses.of(node.bases))))
        self._class_statements.update(node.body)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._scopes.append(ScopeBindings.of((node.args, *node.body)))
        arguments = (*node.args.posonlyargs, *node.args.args)
        if (node in self._class_statements and not node.decorator_list
            and node.name in ("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__")
            and len(arguments) == 2 and not variadic_parameters(node.args)
            and not node.args.kwonlyargs
            and not any({"isinstance", "NotImplemented", "*"} & scope for scope in self._scopes)):
            for statement in node.body:
                match statement:
                    case ast.If(
                        test=ast.UnaryOp(op=ast.Not(), operand=ast.Call(
                            func=ast.Name(id="isinstance"),
                            args=[ast.Name(id=foreign), _], keywords=[],
                        ) as check),
                        body=[ast.Return(value=ast.Name(id="NotImplemented"))], orelse=[],
                    ) if foreign == arguments[1].arg:
                        self._comparison_guards.add(check)
        self.generic_visit(node)
        self._scopes.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        # Async special methods do not return Python's comparison result.
        self._scopes.append(ScopeBindings.of((node.args, *node.body)))
        self.generic_visit(node)
        self._scopes.pop()

    def visit_Call(self, node: ast.Call) -> None:
        match node:
            case ast.Call(func=ast.Name(id=isinstance.__name__), args=[_, target]) \
                    if node not in self._comparison_guards:
                self.checked.append((self.path, node.lineno, frozenset(NamedClasses.of((target,)))))
        self.generic_visit(node)


@dataclass(frozen=True, slots=True)
class QualifiedName:
    """A module or class as Python imports it, one part per dotted segment."""

    parts: tuple[str, ...]

    @classmethod
    def of(cls, dotted: str) -> QualifiedName:
        """An import statement's module text, split once where the AST hands it over."""
        return cls(tuple(part for part in dotted.split(".") if part))

    @classmethod
    def of_class(cls, declared: type) -> QualifiedName:
        """A live class's name, as its module and qualified name declare it."""
        return cls.of(declared.__module__).joined(cls.of(declared.__qualname__))

    def child(self, name: str) -> QualifiedName:
        return QualifiedName((*self.parts, name))

    def joined(self, other: QualifiedName) -> QualifiedName:
        return QualifiedName((*self.parts, *other.parts))

    @property
    def parent(self) -> QualifiedName:
        return QualifiedName(self.parts[:-1])

    @property
    def name(self) -> str:
        return self.parts[-1]

    def ancestors(self) -> tuple[QualifiedName, ...]:
        """This name and each enclosing one, nearest first, down to the empty root."""
        return tuple(QualifiedName(self.parts[:end]) for end in range(len(self.parts), -1, -1))

    def __str__(self) -> str:
        return ".".join(self.parts)


@dataclass(frozen=True, slots=True)
class Declaration:
    """One declaring statement on main and the module path that holds it, so two declarations
    spelled alike stay two."""

    path: str

    def under(self, paths: tuple[str, ...]) -> bool:
        return any(PurePosixPath(self.path).is_relative_to(path) for path in paths)


@dataclass(frozen=True, slots=True)
class MemberAnswer:
    """The exact location-free AST comparison digest, not the statement that supplied it."""

    line: int
    shape: bytes


@dataclass(frozen=True, slots=True)
class DeclaredFunction(Declaration):
    """A function's declaration location, never its deferred executable body."""

    line: int


class DecoratorNames(NamedClasses):
    """The classes a decorator list names; ``@dataclass(frozen=True)`` names the class it calls."""

    def visit_Call(self, node: ast.Call) -> None:
        self.visit(node.func)


class ClassAnswers(ast.NodeVisitor):
    """Each member a class body declares by name, with its declaration. A field counts only on
    a dataclass, and a name ``type`` reads per class never counts."""

    def __init__(self, declared: ast.ClassDef, per_class: frozenset[str]) -> None:
        self.fields = dataclass.__name__ in DecoratorNames.of(declared.decorator_list)
        self.per_class = per_class
        self.found: dict[str, MemberAnswer] = {}

    @classmethod
    def of(cls, declared: ast.ClassDef, per_class: frozenset[str]) -> dict[str, MemberAnswer]:
        answers = cls(declared, per_class)
        for member in declared.body:
            answers.visit(member)
        return answers.found

    def record(self, name: str, member: ast.stmt) -> None:
        if name not in self.per_class:
            self.found[name] = MemberAnswer(
                member.lineno,
                hashlib.blake2b(ast.dump(member).encode(), digest_size=16).digest(),
            )

    def generic_visit(self, node: ast.AST) -> None:
        """Only the body's own statements declare members."""

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.record(node.name, node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.record(node.name, node)

    def visit_Assign(self, node: ast.Assign) -> None:
        match node.targets:
            case [ast.Name(id=name)]:
                self.record(name, node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        """A field is inherited only between dataclasses, and only one with a default restates."""
        match node:
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr()) if self.fields:
                self.record(name, node)
