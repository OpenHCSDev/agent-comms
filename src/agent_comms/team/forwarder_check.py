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


def forwarders_added(diff, sources=()):
    """Lines a diff adds that only hand a call to another object. A subclass answering a question its base declares
    (sources: the files after the change) is a per-state override, which is the polymorphism the paper asks for.
    A call that passes the holder itself (`return self.state.ready(self)`) asks the current state object to decide
    for this owner: that is the state pattern doing the deciding, not a hand-off."""
    kept = overrides(sources)
    state_call = re.compile(r'return self\.\w+\.\w+\((?:[^()]*,\s*)?self\b')
    defs = lambda text: re.search(r'def (\w+)', text)
    return ([m.group(0).strip() for m in FORWARDER.finditer(diff)
             if not (defs(m.group(0)) and defs(m.group(0)).group(1) in kept) and not state_call.search(m.group(0))]
            + [f'def {m.group(2)} -> self.?.{m.group(2)}' for m in FORWARD_BODY.finditer(diff)
               if m.group(2) not in kept and not state_call.search(diff[m.start():m.end() + 200].split('\n+', 2)[1] if '\n+' in diff[m.start():m.end()+200] else '')])
