from __future__ import annotations

import json
import sys

import click
import pytest
from click.testing import CliRunner
from typer.main import get_command

from cli.main import main
from tests._cli import app_edition_exclusions_blocked


@pytest.fixture
def app_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "agnes-app-bundle.json").write_text(json.dumps({"edition": "app"}), encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(bundle))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    return bundle


def _run_main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["agnes", *argv])
    try:
        main()
    except SystemExit as exc:
        code = exc.code or 0
    else:
        code = 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _command_tree(command, path=()):
    yield list(path), command
    if isinstance(command, click.Group):
        context = click.Context(command, info_name="agnes")
        for name in command.list_commands(context):
            child = command.get_command(context, name)
            if child is not None:
                yield from _command_tree(child, (*path, name))


def test_help_for_the_whole_command_tree_needs_none_of_the_packages_the_app_edition_leaves_out(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")

    with app_edition_exclusions_blocked(fresh_modules=True) as attempts:
        import cli.main as fresh_main

        root = get_command(fresh_main.app)
        failures = []
        for path, _ in _command_tree(root):
            result = CliRunner().invoke(root, [*path, "--help"])
            if result.exit_code != 0:
                failures.append((path, repr(result.exception)))

    assert not attempts, "\n".join(f"{package} imported via {chain}" for chain, package in attempts)
    assert not failures


@pytest.mark.parametrize(
    "argv, command",
    [
        (["query", "select 1", "--json"], "query"),
        (["admin", "metrics", "validate", "--json"], "admin metrics validate"),
    ],
)
def test_a_command_outside_the_app_cli_fails_with_a_typed_error_before_it_runs(
    app_bundle, monkeypatch, capsys, argv, command
):
    code, out, _ = _run_main(monkeypatch, capsys, *argv)

    assert code == 1
    body = json.loads(out)
    assert body["error"] == "command_unavailable_in_app"
    assert body["command"] == command


def test_the_commands_the_app_runs_and_every_help_page_are_not_refused(app_bundle, monkeypatch, capsys):
    monkeypatch.setattr(
        "cli.commands.status._identity_for_status",
        lambda: {"profile": "default", "api_url": "https://agnes.example.com", "signed_in": True},
    )

    code, out, _ = _run_main(monkeypatch, capsys, "status", "--json")
    assert code == 0
    assert json.loads(out)["api_url"] == "https://agnes.example.com"

    code, out, _ = _run_main(monkeypatch, capsys, "query", "--help")
    assert code == 0
    assert "Usage" in out


def test_a_missing_excluded_module_ends_in_a_typed_error_through_the_real_entry_point(app_bundle, monkeypatch, capsys):
    def _needs_pyarrow(*_args, **_kwargs):
        raise ModuleNotFoundError("No module named 'pyarrow'", name="pyarrow")

    monkeypatch.setattr("cli.main._enforce_app_edition", lambda ctx: None)
    monkeypatch.setattr("cli.lib.snapshot.disk_info", _needs_pyarrow)
    code, out, _ = _run_main(monkeypatch, capsys, "disk-info", "--json")
    assert code == 1
    assert json.loads(out)["error"] == "command_unavailable_in_app"

    monkeypatch.setattr("cli.commands.status._identity_for_status", _needs_pyarrow)
    code, out, _ = _run_main(monkeypatch, capsys, "status", "--json")
    assert code == 1
    assert json.loads(out)["error"] == "app_bundle_incomplete"
