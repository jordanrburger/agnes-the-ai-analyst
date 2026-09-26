"""The root conftest caches typer's click tree per app shape (``_cached_get_command``)."""

from __future__ import annotations

import typer
import typer.testing
from typer.testing import CliRunner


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
    assert typer.testing._get_command(parent) is typer.testing._get_command(parent)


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
