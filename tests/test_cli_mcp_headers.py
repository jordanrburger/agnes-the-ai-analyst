import json

from cli.commands.mcp import mcp_app
from tests._cli import CliRunner


def test_headers_prints_one_json_object_with_the_stored_token(monkeypatch):
    monkeypatch.setattr("cli.commands.mcp.get_token", lambda: "pat-123")
    result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"Authorization": "Bearer pat-123"}
    assert result.stdout.count("\n") == 1


def test_headers_without_a_token_prints_empty_object_and_fails(monkeypatch):
    monkeypatch.setattr("cli.commands.mcp.get_token", lambda: None)
    result = CliRunner().invoke(mcp_app, ["headers"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {}
    assert "no Agnes token; run `agnes auth login`" in result.stderr


def test_headers_never_echoes_the_token_to_stderr(monkeypatch):
    monkeypatch.setattr("cli.commands.mcp.get_token", lambda: "pat-secret")
    result = CliRunner().invoke(mcp_app, ["headers"])
    assert "pat-secret" not in result.stderr


def test_headers_is_a_visible_subcommand():
    result = CliRunner().invoke(mcp_app, ["--help"])
    assert "headers" in result.stdout
