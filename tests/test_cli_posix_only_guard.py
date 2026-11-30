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
    "is missing on Windows, so the CLI crashes there when it is reached. Guard it with "
    'hasattr(os, "<name>"), a sys.platform or os.name branch, or a try whose handler names '
    "AttributeError (ImportError for an import)."
)


def _platform_test(node: ast.expr, name: str) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
            if (sub.value.id, sub.attr) in (("sys", "platform"), ("os", "name")):
                return True
        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "hasattr":
            if len(sub.args) == 2 and isinstance(sub.args[1], ast.Constant) and sub.args[1].value == name:
                return True
    return False


def _catches(handler: ast.ExceptHandler, wanted: str) -> bool:
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(n, ast.Name) and n.id == wanted for n in names)


def _guarded(chain: list[ast.AST], name: str, error: str) -> bool:
    for parent, child in zip(chain, chain[1:]):
        if isinstance(parent, (ast.If, ast.IfExp)) and _platform_test(parent.test, name):
            return True
        if isinstance(parent, ast.Try) and child in parent.body and any(_catches(h, error) for h in parent.handlers):
            return True
    return False


def _offenders(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []

    def visit(node: ast.AST, chain: list[ast.AST]) -> None:
        chain = [*chain, node]
        hit: tuple[str, str] | None = None
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.attr in POSIX_ONLY.get(node.value.id, ()):
                hit = (f"{node.value.id}.{node.attr}", "AttributeError")
        elif isinstance(node, ast.ImportFrom) and node.module in POSIX_ONLY:
            bad = [a.name for a in node.names if a.name in POSIX_ONLY[node.module]]
            if bad:
                hit = (f"from {node.module} import {', '.join(bad)}", "ImportError")
        elif isinstance(node, ast.Import):
            bad = [a.name for a in node.names if a.name.split(".")[0] in POSIX_ONLY_MODULES]
            if bad:
                hit = (f"import {', '.join(bad)}", "ImportError")
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in POSIX_ONLY_MODULES:
            hit = (f"from {node.module} import ...", "ImportError")
        if hit and not _guarded(chain, hit[0].rsplit(".", 1)[-1], hit[1]):
            found.append((node.lineno, hit[0]))
        for child in ast.iter_child_nodes(node):
            visit(child, chain)

    visit(tree, [])
    return found


def test_no_posix_only_call_in_cli_is_reached_unguarded_on_windows():
    offenders = [
        f"{path.relative_to(ROOT)}:{line}: {what}"
        for path in sorted((ROOT / "cli").rglob("*.py"))
        for line, what in _offenders(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert offenders == [], f"{offenders} {FIX}"
