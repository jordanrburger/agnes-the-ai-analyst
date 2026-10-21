from __future__ import annotations

import ast
from collections.abc import Iterable

from scripts.ci.coverage_map import CLASS_BODY, MODULE_SCOPE

_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_COMPOUND = (ast.If, ast.Try, *((ast.TryStar,) if hasattr(ast, "TryStar") else ()))


def target_names(target: ast.expr) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        return {name for element in target.elts for name in target_names(element)}
    if isinstance(target, ast.Starred):
        return target_names(target.value)
    if isinstance(target, ast.Attribute):
        return {target.attr}
    if isinstance(target, ast.Subscript):
        return target_names(target.value)
    return set()


def bound_names(node: ast.stmt) -> set[str] | None:
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(alias.asname or alias.name).split(".", 1)[0] for alias in node.names}
    if isinstance(node, ast.Assign):
        return {name for target in node.targets for name in target_names(target)}
    if isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        return target_names(node.target)
    if isinstance(node, _DEFINITIONS):
        return {node.name}
    if isinstance(node, ast.Pass) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
        return set()
    if isinstance(node, _COMPOUND):
        names: set[str] = set()
        handlers = getattr(node, "handlers", [])
        children = [
            *node.body,
            *node.orelse,
            *getattr(node, "finalbody", []),
            *(statement for handler in handlers for statement in handler.body),
        ]
        names.update(handler.name for handler in handlers if handler.name)
        for child in children:
            found = bound_names(child)
            if found is None:
                return None
            names |= found
        return names
    return None


def referenced(nodes: Iterable[ast.AST], members: bool = True) -> set[str]:
    names: set[str] = set()
    for node in nodes:
        for child in ast.walk(node):
            if isinstance(child, ast.Name):
                names.add(child.id)
            elif members and isinstance(child, ast.Attribute):
                names.add(child.attr)
    return names


def attributes(nodes: Iterable[ast.AST]) -> set[str]:
    return {child.attr for node in nodes for child in ast.walk(node) if isinstance(child, ast.Attribute)}


def statement_at(body: list[ast.stmt], line: int) -> ast.stmt | None:
    for statement in body:
        start = min([statement.lineno, *(d.lineno for d in getattr(statement, "decorator_list", []))])
        if start <= line <= (statement.end_lineno or statement.lineno):
            return statement
    return None


def class_at(tree: ast.Module, scope: str) -> ast.ClassDef | None:
    body: list[ast.stmt] = tree.body
    found = None
    for name in scope.split(".")[:-1]:
        found = next((node for node in body if isinstance(node, ast.ClassDef) and node.name == name), None)
        if found is None:
            return None
        body = found.body
    return found


def binds_a_literal(source: str, table: list[str], line: int) -> bool:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return False
    scope = table[line] if line < len(table) else MODULE_SCOPE
    owner = class_at(tree, scope) if scope.endswith("." + CLASS_BODY) else tree
    statement = statement_at(owner.body, line) if owner is not None else None
    return (
        isinstance(statement, (ast.Assign, ast.AnnAssign))
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


class Names:
    def __init__(self) -> None:
        self.module: set[str] = set()
        self.members: set[str] = set()
        self.whole: set[str] = set()


def changed_names(source: str, table: list[str], lines: Iterable[int]) -> Names | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    names = Names()
    for line in lines:
        scope = table[line] if line < len(table) else MODULE_SCOPE
        if scope == MODULE_SCOPE:
            body = tree.body
            target = names.module
        elif scope.endswith("." + CLASS_BODY):
            owner = class_at(tree, scope)
            if owner is None:
                return None
            names.module.add(scope.split(".", 1)[0])
            body = owner.body
            target = names.members
            if statement_at(body, line) is None:
                names.whole.add(scope[: -len("." + CLASS_BODY)])
                continue
        else:
            *owners, leaf = scope.split(".")
            (names.members if owners else names.module).add(leaf)
            if owners:
                names.module.add(owners[0])
            continue
        statement = statement_at(body, line)
        if statement is None:
            continue
        found = bound_names(statement)
        if found is None:
            return None
        target |= found
    return names


def _class_head(node: ast.ClassDef) -> list[ast.AST]:
    return [
        *node.bases,
        *node.keywords,
        *node.decorator_list,
        *(child for child in node.body if not isinstance(child, _DEFINITIONS)),
    ]


def _uses(nodes: list[ast.AST], names: Names, qualified: bool) -> bool:
    if referenced(nodes, members=False) & names.module:
        return True
    found = attributes(nodes)
    return bool(found & names.members or (qualified and found & names.module))


def _close(body: list[ast.stmt], names: Names, qualified: bool) -> bool:
    grew = False
    for statement in body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(statement, ast.ClassDef):
            if statement.name not in names.module and _uses(_class_head(statement), names, qualified):
                names.module.add(statement.name)
                grew = True
            continue
        if not _uses([statement], names, qualified):
            continue
        found = bound_names(statement)
        if found is None:
            raise LookupError
        if found - names.module:
            names.module |= found
            grew = True
    return grew


def top_level_definitions(source: str) -> set[str]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    defined: set[str] = set()
    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            continue
        defined |= bound_names(statement) or set()
    return defined


def dependent_scopes(source: str, names: Names, qualified: bool = False) -> tuple[set[str], Names] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    closure = Names()
    closure.module = set(names.module)
    closure.members = set(names.members)
    closure.whole = set(names.whole)
    try:
        while _close(tree.body, closure, qualified):
            pass
    except LookupError:
        return None
    scopes: set[str] = set()

    def visit(parent: ast.AST, prefix: str, whole: bool) -> None:
        for node in ast.iter_child_nodes(parent):
            if isinstance(node, ast.ClassDef):
                inside = whole or f"{prefix}{node.name}" in closure.whole
                if inside or _uses(_class_head(node), closure, qualified):
                    scopes.add(f"{prefix}{node.name}.{CLASS_BODY}")
                visit(node, f"{prefix}{node.name}.", inside)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if whole or _uses([node], closure, qualified):
                    scopes.add(prefix + node.name)
            else:
                visit(node, prefix, whole)

    visit(tree, "", False)
    return scopes, closure
