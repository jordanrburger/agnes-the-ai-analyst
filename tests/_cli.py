from __future__ import annotations

import builtins
import contextlib
import os
import sys
import threading
from pathlib import Path
from typing import Any

import typer.testing
from click.testing import CliRunner as _ClickCliRunner
from typer.main import get_command

_commands: dict[tuple, tuple] = {}


def _shape(app: typer.Typer) -> tuple:
    """``app`` and every nested Typer app, as ids plus registered command counts and callback presence."""
    return (
        id(app),
        len(app.registered_commands),
        app.registered_callback is not None,
        tuple(_shape(group.typer_instance) for group in app.registered_groups if group.typer_instance),
    )


def command_for(app: typer.Typer):
    """The click command tree for ``app``, built once per shape of the tree."""
    key = _shape(app)
    hit = _commands.get(key)
    if hit is not None and hit[0] is app:
        return hit[1]
    command = get_command(app)
    _commands[key] = (app, command)
    return command


class CliRunner(typer.testing.CliRunner):
    """``typer.testing.CliRunner`` that invokes the cached command tree for ``app``."""

    def invoke(self, app: typer.Typer, *args: Any, **kwargs: Any):  # type: ignore[override]
        return _ClickCliRunner.invoke(self, command_for(app), *args, **kwargs)


_OWN_PACKAGE_ROOTS = frozenset({"cli", "src", "app", "connectors", "services"})


_TESTS_DIR = Path(__file__).resolve().parent


def _is_tests_dir(entry: str) -> bool:
    try:
        return Path(entry or ".").resolve() == _TESTS_DIR
    except OSError:
        return False


@contextlib.contextmanager
def app_edition_exclusions_blocked(*, only_current_thread: bool = False, fresh_modules: bool = False):
    from cli.edition import OMITTED_PACKAGE_ROOTS

    attempts: list[tuple[str, str]] = []
    real_import = builtins.__import__
    owner = threading.get_ident()

    def guarded(name, globals=None, locals=None, fromlist=(), level=0):
        root = name.split(".", 1)[0]
        if level == 0 and root in OMITTED_PACKAGE_ROOTS and (not only_current_thread or threading.get_ident() == owner):
            importer = (globals or {}).get("__name__", "")
            if importer.split(".", 1)[0] in _OWN_PACKAGE_ROOTS:
                chain, frame = [], sys._getframe(1)
                while frame is not None:
                    module = frame.f_globals.get("__name__", "")
                    if module.split(".", 1)[0] in _OWN_PACKAGE_ROOTS:
                        chain.append(f"{module}:{frame.f_lineno}")
                    frame = frame.f_back
                attempts.append((" <- ".join(chain), root))
            raise ModuleNotFoundError(f"No module named {root!r}", name=root)
        return real_import(name, globals, locals, fromlist, level)

    saved = {}
    saved_path = list(sys.path)
    if fresh_modules:
        saved = {name: mod for name, mod in sys.modules.items() if name.split(".", 1)[0] in _OWN_PACKAGE_ROOTS}
        for name in saved:
            del sys.modules[name]
        sys.path[:] = [entry for entry in sys.path if not _is_tests_dir(entry)]
    builtins.__import__ = guarded
    try:
        yield attempts
    finally:
        builtins.__import__ = real_import
        sys.path[:] = saved_path
        if fresh_modules:
            for name in [n for n in sys.modules if n.split(".", 1)[0] in _OWN_PACKAGE_ROOTS]:
                del sys.modules[name]
            sys.modules.update(saved)


def run_agnes_main(monkeypatch, capsys, *argv: str) -> tuple[int, str, str]:
    from cli.client import _close_shared_client
    from cli.main import main

    monkeypatch.setattr(sys, "argv", ["agnes", *argv])
    capsys.readouterr()
    code = 0
    environ = dict(os.environ)
    _close_shared_client()
    try:
        main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        _close_shared_client()
        for name in set(os.environ) - set(environ):
            del os.environ[name]
        os.environ.update(environ)
    captured = capsys.readouterr()
    return code, captured.out, captured.err
