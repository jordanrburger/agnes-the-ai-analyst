from __future__ import annotations

import ast
import io
from pathlib import Path

from cli import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
FIX = (
    "names no encoding, so Windows reads or writes it in the ANSI codepage. A file the user hands the CLI: "
    'cli.lib.user_input.read_user_text. A file Agnes writes or reads back itself: encoding="utf-8". '
    "A binary mode is seen only as a literal or a conditional between two."
)


def _is_binary(mode: ast.expr | None) -> bool:
    if isinstance(mode, ast.IfExp):
        return _is_binary(mode.body) and _is_binary(mode.orelse)
    return isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" in mode.value


def _mode(call: ast.Call, positional: int) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == "mode":
            return kw.value
    return call.args[positional] if len(call.args) > positional else None


def _leaves_encoding_to_the_locale(call: ast.Call) -> bool:
    func = call.func
    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
    if any(kw.arg == "encoding" for kw in call.keywords):
        return False
    if name == "read_text":
        return not call.args
    if name == "write_text":
        return len(call.args) < 2
    if name != "open":
        return False
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in ("webbrowser", "os"):
        return False
    builtin = isinstance(func, ast.Name) or (isinstance(func.value, ast.Name) and func.value.id == "io")
    return not _is_binary(_mode(call, 1 if builtin else 0))


def test_no_text_io_in_cli_leaves_the_encoding_to_the_locale():
    offenders = []
    for path in sorted((ROOT / "cli").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and _leaves_encoding_to_the_locale(node):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: {ast.unparse(node)}")
    assert offenders == [], f"{offenders} {FIX}"


def test_windows_stdin_is_switched_to_utf8(monkeypatch):
    piped = io.TextIOWrapper(io.BytesIO("\ufeffZażółć, Łódź".encode()), encoding="cp1252")
    monkeypatch.setattr("sys.stdin", piped)
    monkeypatch.setattr("sys.stdout", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    monkeypatch.setattr("sys.stderr", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    cli_main._force_utf8_stdio()
    assert piped.read() == "Zażółć, Łódź"
