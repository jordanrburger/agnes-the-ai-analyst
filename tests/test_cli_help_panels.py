from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import typer

from cli.main import (
    _PANEL_ADMIN,
    _PANEL_AGENTS_TOOLS,
    _PANEL_DATA_QUERIES,
    _PANEL_GETTING_STARTED,
    _PANEL_LIBRARY_STACK,
    _PANEL_PUBLISHING_APPS,
    _PANEL_SEMANTICS_KNOWLEDGE,
    _PANEL_SUPPORT,
    _PANEL_WORKSPACE_INTERNALS,
    app,
)

_ALLOWED_PANELS = {
    _PANEL_GETTING_STARTED,
    _PANEL_DATA_QUERIES,
    _PANEL_SEMANTICS_KNOWLEDGE,
    _PANEL_AGENTS_TOOLS,
    _PANEL_LIBRARY_STACK,
    _PANEL_PUBLISHING_APPS,
    _PANEL_WORKSPACE_INTERNALS,
    _PANEL_SUPPORT,
    _PANEL_ADMIN,
}


def _is_hidden_group(group) -> bool:
    hidden = group.hidden
    if isinstance(hidden, typer.models.DefaultPlaceholder):
        hidden = getattr(group.typer_instance.info, "hidden", False)
        if isinstance(hidden, typer.models.DefaultPlaceholder):
            hidden = False
    return bool(hidden)


def test_every_visible_top_level_command_has_an_allowed_panel():
    missing = []
    for cmd in app.registered_commands:
        if cmd.hidden:
            continue
        if cmd.rich_help_panel not in _ALLOWED_PANELS:
            missing.append(("command", cmd.name, cmd.rich_help_panel))

    for group in app.registered_groups:
        if _is_hidden_group(group):
            continue
        if group.rich_help_panel not in _ALLOWED_PANELS:
            missing.append(("group", group.name, group.rich_help_panel))

    assert not missing, (
        "top-level commands must declare rich_help_panel from the allowed "
        f"set {sorted(_ALLOWED_PANELS)} in cli/main.py: {missing}"
    )


_LINT_PATH = Path(__file__).parent.parent / "scripts" / "cli_help_lint.py"


@pytest.fixture(scope="module")
def lint():
    spec = importlib.util.spec_from_file_location("cli_help_lint", _LINT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_help_text_violations_only_shrink(lint):
    current = lint.current_violations()
    committed = lint.committed_violations()
    assert committed is not None, f"missing {lint.SNAPSHOT_PATH}; run: python scripts/cli_help_lint.py --write"
    new = sorted(set(current) - set(committed))
    stale = sorted(set(committed) - set(current))
    rules = "\n".join(f"  {rule}: {text}" for rule, text in lint.RULES.items())
    assert new == [], (
        "New CLI help text breaks the help rules (command-ux.md, Help text):\n  "
        + "\n  ".join(new)
        + f"\nRules:\n{rules}\nFix the help text; never add the line to the frozen list."
    )
    assert stale == [], (
        "These help texts now follow the rules (good!) — shrink the frozen list:\n  "
        + "\n  ".join(stale)
        + "\nRun: python scripts/cli_help_lint.py --write"
    )
    assert current == committed, "the frozen list must be sorted; run: python scripts/cli_help_lint.py --write"


def test_no_command_group_takes_a_positional_argument():
    offenders = []

    def walk(command, path):
        subcommands = getattr(command, "commands", None)
        if subcommands is None:
            return
        if any(param.param_type_name == "argument" for param in command.params):
            offenders.append(path)
        for name, sub in subcommands.items():
            walk(sub, f"{path} {name}")

    walk(typer.main.get_command(app), "agnes")
    assert offenders == [], (
        "A group reads every word after its positional argument as a subcommand, so "
        f"`<command> <value> --json` fails with a missing argument. Register these as commands: {offenders}"
    )
