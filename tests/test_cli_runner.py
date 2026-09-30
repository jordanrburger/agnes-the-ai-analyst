"""``tests/_cli.py::CliRunner`` reuses an app's click tree until the app changes shape."""

from __future__ import annotations

import re
from pathlib import Path

import typer

from tests._cli import CliRunner, command_for


def _app_with_a_nested_group() -> tuple[typer.Typer, typer.Typer]:
    parent, child = typer.Typer(), typer.Typer()

    @child.callback()
    def snapshot() -> None:
        """A group, so its commands are subcommands."""

    @child.command()
    def take() -> None:
        print("took")

    parent.add_typer(child, name="snapshot")
    return parent, child


def test_the_tree_is_built_once_per_app():
    parent, _ = _app_with_a_nested_group()
    assert command_for(parent) is command_for(parent)


def test_a_command_added_to_a_nested_app_is_visible():
    parent, child = _app_with_a_nested_group()
    runner = CliRunner()
    assert runner.invoke(parent, ["snapshot", "take"]).exit_code == 0

    @child.command()
    def status() -> None:
        print("status ok")

    result = runner.invoke(parent, ["snapshot", "status"])
    assert result.exit_code == 0, result.output
    assert "status ok" in result.output


def test_input_and_env_reach_the_command():
    app = typer.Typer()

    @app.command()
    def echo(name: str = typer.Option(..., prompt=True)) -> None:
        import os

        print(f"{name}:{os.environ.get('AGNES_PROBE')}")

    result = CliRunner().invoke(app, [], input="bob\n", env={"AGNES_PROBE": "x"})
    assert result.exit_code == 0, result.output
    assert "bob:x" in result.output


def test_no_test_uses_typers_runner_directly():
    tests_dir = Path(__file__).parent
    root = tests_dir.parent
    offenders = [
        str(path.relative_to(root))
        for path in sorted([*tests_dir.rglob("*.py"), *(root / "connectors").rglob("*.py")])
        if path.name != "_cli.py"
        and re.search(
            r"^\s*from typer\.testing import|typer\.testing\.CliRunner\(",
            path.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
    ]
    assert not offenders, f"import CliRunner from tests._cli instead of typer.testing in: {offenders}"
