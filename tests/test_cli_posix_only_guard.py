from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

POSIX_ONLY = {
    "os": {
        "WNOHANG",
        "chown",
        "chroot",
        "fchmod",
        "fchown",
        "fork",
        "forkpty",
        "fpathconf",
        "fstatvfs",
        "getegid",
        "geteuid",
        "getgid",
        "getgroups",
        "getloadavg",
        "getpgid",
        "getpgrp",
        "getsid",
        "getuid",
        "killpg",
        "lchmod",
        "lchown",
        "mkfifo",
        "mknod",
        "nice",
        "openpty",
        "pathconf",
        "setegid",
        "seteuid",
        "setgid",
        "setpgid",
        "setpgrp",
        "setsid",
        "setuid",
        "statvfs",
        "sync",
        "sysconf",
        "ttyname",
        "uname",
        "wait3",
        "wait4",
    },
    "signal": {
        "SIGALRM",
        "SIGCHLD",
        "SIGCONT",
        "SIGHUP",
        "SIGKILL",
        "SIGPIPE",
        "SIGQUIT",
        "SIGTSTP",
        "SIGUSR1",
        "SIGUSR2",
        "SIGWINCH",
        "alarm",
        "pause",
        "pthread_kill",
        "setitimer",
        "siginterrupt",
    },
}
POSIX_ONLY_MODULES = {
    "crypt",
    "curses",
    "fcntl",
    "grp",
    "posix",
    "pty",
    "pwd",
    "readline",
    "resource",
    "syslog",
    "termios",
    "tty",
}
FIX = (
    "is missing on Windows, so the CLI crashes there when it is reached. Reach it only where the name "
    'exists: behind hasattr(os, "<name>") for that name, the non-Windows side of a sys.platform or os.name test, '
    "after an early return on Windows, or in a try whose handler names AttributeError (ImportError for an import)."
)
NEITHER = (False, False)


def _is_platform(node: ast.expr) -> bool:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return (node.value.id, node.attr) in (("sys", "platform"), ("os", "name"))
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "platform"
    )


def _windowsy(value: object) -> bool:
    return isinstance(value, str) and (value == "nt" or value.lower().startswith("win"))


def _mentions_windows(node: ast.expr) -> bool:
    if isinstance(node, ast.Call):
        return _mentions_windows(node.func)
    word = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    return "windows" in word.lower()


def _compare_sides(test: ast.Compare) -> tuple[bool, bool]:
    op, right = test.ops[0], test.comparators[0]
    values = right.elts if isinstance(right, (ast.Tuple, ast.List, ast.Set)) else [right]
    constants = [v.value for v in values if isinstance(v, ast.Constant)]
    if len(constants) != len(values):
        return NEITHER
    windows = [_windowsy(v) for v in constants]
    if isinstance(op, (ast.Eq, ast.Is, ast.In)):
        return (False, True) if all(windows) else (True, False) if not any(windows) else NEITHER
    if isinstance(op, (ast.NotEq, ast.IsNot, ast.NotIn)) and all(windows):
        return True, False
    return NEITHER


def _safe_sides(test: ast.expr, name: str | None) -> tuple[bool, bool]:
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        when_true, when_false = _safe_sides(test.operand, name)
        return when_false, when_true
    if isinstance(test, ast.BoolOp):
        sides = [_safe_sides(v, name) for v in test.values]
        if isinstance(test.op, ast.And):
            return any(t for t, _ in sides), all(f for _, f in sides)
        return all(t for t, _ in sides), any(f for _, f in sides)
    if isinstance(test, ast.Call) and isinstance(test.func, ast.Name) and test.func.id == "hasattr":
        named = test.args[1] if len(test.args) == 2 else None
        return (name is not None and isinstance(named, ast.Constant) and named.value == name), False
    if isinstance(test, ast.Call) and isinstance(test.func, ast.Attribute) and test.func.attr == "startswith":
        if _is_platform(test.func.value) and test.args and isinstance(test.args[0], ast.Constant):
            return (False, True) if _windowsy(test.args[0].value) else NEITHER
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and _is_platform(test.left):
        return _compare_sides(test)
    if _mentions_windows(test):
        return False, True
    return NEITHER


def _catches(handler: ast.ExceptHandler, wanted: str) -> bool:
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(n, ast.Name) and n.id == wanted for n in names)


def _returns_early_on_windows(stmt: ast.stmt, name: str | None) -> bool:
    return (
        isinstance(stmt, ast.If)
        and not stmt.orelse
        and isinstance(stmt.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))
        and _safe_sides(stmt.test, name)[1]
    )


def _guarded(node: ast.AST, parents: dict[ast.AST, ast.AST], name: str | None, error: str) -> bool:
    child, parent = node, parents.get(node)
    while parent is not None:
        if isinstance(parent, ast.If) and (child in parent.body or child in parent.orelse):
            if _safe_sides(parent.test, name)[0 if child in parent.body else 1]:
                return True
        if isinstance(parent, ast.IfExp) and child is not parent.test:
            if _safe_sides(parent.test, name)[0 if child is parent.body else 1]:
                return True
        if isinstance(parent, ast.BoolOp) and child in parent.values:
            earlier = parent.values[: parent.values.index(child)]
            side = 0 if isinstance(parent.op, ast.And) else 1
            if any(_safe_sides(v, name)[side] for v in earlier):
                return True
        if isinstance(parent, ast.Try) and child in parent.body and any(_catches(h, error) for h in parent.handlers):
            return True
        for field in ("body", "orelse", "finalbody"):
            block = getattr(parent, field, None)
            if isinstance(block, list) and child in block:
                if any(_returns_early_on_windows(s, name) for s in block[: block.index(child)]):
                    return True
        child, parent = parent, parents.get(parent)
    return False


class _CanonicalModuleNames(ast.NodeTransformer):
    def __init__(self, aliases: dict[str, str]) -> None:
        self.aliases = aliases

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id in self.aliases:
            return ast.copy_location(ast.Name(id=self.aliases[node.id], ctx=node.ctx), node)
        return node


def _canonical(tree: ast.AST) -> ast.AST:
    aliases = {
        alias.asname: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.asname and alias.name in POSIX_ONLY
    }
    return _CanonicalModuleNames(aliases).visit(tree) if aliases else tree


def _hit(node: ast.AST) -> tuple[str, str | None] | None:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.attr in POSIX_ONLY.get(node.value.id, ()):
            return f"{node.value.id}.{node.attr}", node.attr
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
        if len(node.args) == 2 and isinstance(node.args[0], ast.Name) and isinstance(node.args[1], ast.Constant):
            if node.args[1].value in POSIX_ONLY.get(node.args[0].id, ()):
                return f"getattr({node.args[0].id}, {node.args[1].value!r})", str(node.args[1].value)
    elif isinstance(node, ast.Import):
        bad = [a.name for a in node.names if a.name.split(".")[0] in POSIX_ONLY_MODULES]
        if bad:
            return f"import {', '.join(bad)}", None
    elif isinstance(node, ast.ImportFrom):
        module = node.module or ""
        bad = [
            a.name
            for a in node.names
            if module.split(".")[0] in POSIX_ONLY_MODULES or a.name in POSIX_ONLY.get(module, ())
        ]
        if bad:
            return f"from {module} import {', '.join(bad)}", None
    return None


def _offenders(tree: ast.AST) -> list[tuple[int, str]]:
    tree = _canonical(tree)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        hit = _hit(node)
        if hit is None or not isinstance(node, (ast.expr, ast.stmt)):
            continue
        what, name = hit
        if not _guarded(node, parents, name, "AttributeError" if name else "ImportError"):
            found.append((node.lineno, what))
    return sorted(found)


def test_no_posix_only_call_in_cli_is_reached_unguarded_on_windows():
    offenders = [
        f"{path.relative_to(ROOT)}:{line}: {what}"
        for path in sorted((ROOT / "cli").rglob("*.py"))
        for line, what in _offenders(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == [], f"{offenders} {FIX}"
