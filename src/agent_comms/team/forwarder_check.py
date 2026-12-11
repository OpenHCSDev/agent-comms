"""Static AST check for hand-written forwarding overrides on delivered diffs."""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from dataclasses import dataclass

# Eliminate forwarding with inheritance and multiple parents; decompose the hierarchy if it is not sound.
# A forwarder restates an implementation pair (OOPSLA paper, Fig. 3: fields + forwarding leave routes to maintain), so
# nothing the teammate approves, delivers or orders may add or keep one. The cure is the hierarchy, never a
# route: fold the false owner into the real one, or compose the providers as parents.
FORWARDER = re.compile(
    r"^\+[ \t]*(?:def \w+\([^)\n]*\)(?:[ \t]*->[^:\n]+)?:[ \t]*return self\.\w+\.\w+(?:\([^()\n]*\))?[ \t]*$"
    r"|\w+[ \t]*=[ \t]*property\(lambda \w+:[ \t]*\w+\.\w+\.\w+\)"
    r"|def __getattr__\(self)",
    re.M,
)


FORWARD_BODY = re.compile(
    r"^\+([ \t]*)def (\w+)\(self(?:[^)\n]|\n\+)*\)"
    r"(?:[^:\n]|\n\+)*:[ \t]*\n\+\1[ \t]+return self\.\w+\.\2\b", re.M
)  # Every consumed continuation belongs to an added line, never diff context.


@dataclass(frozen=True)
class ClassNames:
    """A class's direct declarations and simple same-module parent names."""

    own: frozenset[str]
    bases: frozenset[str]

    def inherited(self, classes: Mapping[str, ClassNames], seen: frozenset[str] = frozenset()) -> frozenset[str]:
        return frozenset(name for base in self.bases if base in classes and base not in seen
                         for name in classes[base].own | classes[base].inherited(classes, seen | {base}))


class OverrideNames(ast.NodeVisitor):
    """The AST dispatches declarations; bodies and qualified bases are not direct names."""

    def __init__(self) -> None:
        self.classes: dict[str, ClassNames] = {}
        self.names: set[str] = set()

    def generic_visit(self, node: ast.AST) -> None:
        """Do not turn names nested inside an expression or body into declarations."""

    def visit_Module(self, node: ast.Module) -> None:
        for statement in node.body:
            self.visit(statement)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        body, bases = type(self)(), type(self)()
        for statement in node.body:
            body.visit(statement)
        for base in node.bases:
            bases.visit(base)
        self.classes[node.name] = ClassNames(frozenset(body.names), frozenset(bases.names))

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.names.add(node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self.visit(target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.visit(node.target)

    def visit_Name(self, node: ast.Name) -> None:
        self.names.add(node.id)

    @property
    def overrides(self) -> frozenset[str]:
        return frozenset(name for declaration in self.classes.values()
                         for name in declaration.own & declaration.inherited(self.classes))


def overrides(sources):
    """Names answered again for a question a same-module base declares."""
    found = set()
    for text in sources:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        declarations = OverrideNames()
        declarations.visit(tree)
        found.update(declarations.overrides)
    return found


class RecursiveTraversal(ast.NodeVisitor):
    """Prove conditional descent through a declared same-class child, not a foreign provider."""

    def __init__(self) -> None:
        self.returns: dict[tuple[str, str], bool] = {}

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """A function without a declaring class cannot prove a child-provider identity."""
        if node.body and isinstance(node.body[0], ast.Return) and node.body[0].value is not None:
            self.returns[node.name, ast.dump(node.body[0].value)] = False
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)

    @staticmethod
    def same_class(annotation: ast.expr, name: str) -> bool:
        match annotation:
            case ast.Name(id=declared):
                return declared == name
            case ast.Subscript(value=ast.Name(id=declared)):
                return declared == name
            case ast.BinOp(left=child, op=ast.BitOr(), right=ast.Constant(value=None)):
                return RecursiveTraversal.same_class(child, name)
        return False

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        children = {
            statement.target.id for statement in node.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and self.same_class(statement.annotation, node.name)
        }
        for method in node.body:
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not method.body or not isinstance(method.body[0], ast.Return):
                continue
            value = method.body[0].value
            if value is None:
                continue
            proved = False
            match value:
                case ast.IfExp(
                    test=test,
                    body=ast.Call(func=ast.Attribute(
                        value=ast.Attribute(value=ast.Name(id="self"), attr=child), attr=called)),
                    orelse=ast.Attribute(value=ast.Name(id="self"), attr=local),
                ) if child in children and local != child and called == method.name:
                    match test:
                        case ast.Attribute(value=ast.Name(id="self"), attr=guard):
                            proved = guard == child
                        case ast.Compare(left=ast.Attribute(value=ast.Name(id="self"), attr=guard),
                                         ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
                            proved = guard == child
            key = method.name, ast.dump(value)
            self.returns[key] = self.returns.get(key, True) and proved
        # Nested declarations retain their own child types and method bodies.
        for statement in node.body:
            if isinstance(statement, ast.ClassDef):
                self.visit(statement)

    def matches(self, match: re.Match[str], diff: str) -> bool:
        end = diff.find('\n', match.end())
        suffix = diff[match.end():end if end >= 0 else len(diff)]
        returned = (match.group(0).split('\n')[-1] + suffix).lstrip('+ \t')
        try:
            statement = ast.parse(returned).body[0]
        except (SyntaxError, IndexError):
            return False
        return (isinstance(statement, ast.Return)
                and statement.value is not None
                and self.returns.get((match.group(2), ast.dump(statement.value)), False))


def forwarders_added(diff, sources=()):
    """Lines a diff adds that only hand a call to another object. A subclass answering a question its base declares
    (sources: the files after the change) is a per-state override, which is the polymorphism the paper asks for.
    A call that passes the holder itself (`return self.state.ready(self)`) asks the current state object to decide
    for this owner: that is the state pattern doing the deciding, not a hand-off."""
    sources = tuple(sources)
    kept = overrides(sources)
    recursive = RecursiveTraversal()
    for source in sources:
        try:
            recursive.visit(ast.parse(source))
        except SyntaxError:
            continue
    state_call = re.compile(r'return self\.\w+\.\w+\((?:[^()]*,\s*)?self\b')
    defs = lambda text: re.search(r'def (\w+)', text)
    return ([m.group(0).strip() for m in FORWARDER.finditer(diff)
             if not (defs(m.group(0)) and defs(m.group(0)).group(1) in kept) and not state_call.search(m.group(0))]
            + [f'def {m.group(2)} -> self.?.{m.group(2)}' for m in FORWARD_BODY.finditer(diff)
               if m.group(2) not in kept
               and not recursive.matches(m, diff)
               and not state_call.search(diff[m.start():m.end() + 200].split('\n+', 2)[1] if '\n+' in diff[m.start():m.end()+200] else '')])
