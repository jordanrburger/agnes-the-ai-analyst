"""``CliRunner``: typer's test runner, with each app's click command tree built once.

- ``typer.testing.CliRunner.invoke`` rebuilds the whole tree on every call (~67 ms for
  ``cli.main.app``); this one reuses it while the app keeps the same shape.
- The shape covers nested apps, so a command added anywhere in the tree forces a rebuild.
- Tests import ``CliRunner`` from here, not from ``typer.testing``
  (``tests/test_cli_runner.py`` enforces it).
"""

from __future__ import annotations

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
