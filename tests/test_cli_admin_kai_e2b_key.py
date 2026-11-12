from __future__ import annotations

import io
import re
from unittest.mock import MagicMock

import typer

from cli.commands import admin_kai
from cli.commands.admin_kai import admin_kai_app as app
from tests._cli import CliRunner

runner = CliRunner()
VALUE = "e2b_clitest123"


def _resp(status_code: int, json_body: dict | None = None) -> MagicMock:
    m = MagicMock()
    m.status_code = status_code
    m.json.return_value = json_body or {}
    m.text = ""
    m.headers = {}
    return m


def _no_call(*a, **k):
    raise AssertionError("no call expected")


def test_the_key_is_read_through_a_hidden_prompt_on_a_tty(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    calls = []

    def _prompt(text, hide_input=False, **kw):
        calls.append(hide_input)
        return VALUE

    monkeypatch.setattr(typer, "prompt", _prompt)
    assert admin_kai._read_e2b_key_value() == VALUE
    assert calls == [True]


def test_the_key_is_one_line_of_piped_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdin", io.StringIO(VALUE + "\nsecond\n"))
    assert admin_kai._read_e2b_key_value() == VALUE


def test_set_puts_the_value_and_never_prints_it(monkeypatch):
    captured = {}

    def _put(path, json=None, **kw):
        captured.update(path=path, json=json)
        return _resp(204)

    monkeypatch.setattr(admin_kai, "api_put", _put)
    monkeypatch.setattr(admin_kai, "_read_e2b_key_value", lambda: VALUE)
    result = runner.invoke(app, ["e2b-key", "set"])
    assert result.exit_code == 0, result.output
    assert captured == {"path": "/api/admin/kai/e2b-key", "json": {"value": VALUE}}
    assert "clitest123" not in result.output


def test_set_refuses_an_empty_value(monkeypatch):
    monkeypatch.setattr(admin_kai, "_read_e2b_key_value", lambda: "  ")
    monkeypatch.setattr(admin_kai, "api_put", _no_call)
    result = runner.invoke(app, ["e2b-key", "set"])
    assert result.exit_code == 2


def test_set_reports_the_postgres_requirement(monkeypatch):
    refused = _resp(501, {"detail": "requires the Postgres app-state backend"})
    monkeypatch.setattr(admin_kai, "api_put", lambda *a, **k: refused)
    monkeypatch.setattr(admin_kai, "_read_e2b_key_value", lambda: VALUE)
    result = runner.invoke(app, ["e2b-key", "set"])
    assert result.exit_code == 1
    assert "501" in result.output and "Postgres" in result.output
    assert "clitest123" not in result.output


def test_clear_deletes(monkeypatch):
    paths = []
    monkeypatch.setattr(admin_kai, "api_delete", lambda path, **kw: paths.append(path) or _resp(204))
    result = runner.invoke(app, ["e2b-key", "clear"])
    assert result.exit_code == 0, result.output
    assert paths == ["/api/admin/kai/e2b-key"]


def test_status_prints_presence_and_domain_only(monkeypatch):
    monkeypatch.setattr(
        admin_kai, "api_get", lambda path, **kw: _resp(200, {"has_value": True, "domain": "e2b-juliett.dev"})
    )
    result = runner.invoke(app, ["e2b-key", "status"])
    assert result.exit_code == 0, result.output
    assert "E2B key: Set" in result.output
    assert "E2B domain: e2b-juliett.dev" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_status_help_states_it_is_server_only():
    result = runner.invoke(app, ["e2b-key", "status", "--help"])
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "Server-only" in plain and "--scope" in plain


def test_status_when_nothing_is_set(monkeypatch):
    monkeypatch.setattr(admin_kai, "api_get", lambda path, **kw: _resp(200, {"has_value": False, "domain": ""}))
    result = runner.invoke(app, ["e2b-key", "status"])
    assert result.exit_code == 0, result.output
    assert "E2B key: Not set" in result.output
    assert "E2B domain: Not set" in result.output


def test_domain_set_and_clear(monkeypatch):
    bodies = []
    monkeypatch.setattr(admin_kai, "api_put", lambda path, json=None, **kw: bodies.append((path, json)) or _resp(204))
    assert runner.invoke(app, ["e2b-domain", "set", "e2b-juliett.dev"]).exit_code == 0
    assert runner.invoke(app, ["e2b-domain", "set", ""]).exit_code == 0
    assert runner.invoke(app, ["e2b-domain", "set", "--clear"]).exit_code == 0
    assert bodies == [
        ("/api/admin/kai/e2b-domain", {"domain": "e2b-juliett.dev"}),
        ("/api/admin/kai/e2b-domain", {"domain": ""}),
        ("/api/admin/kai/e2b-domain", {"domain": ""}),
    ]


def test_domain_refuses_a_domain_and_clear_together(monkeypatch):
    monkeypatch.setattr(admin_kai, "api_put", _no_call)
    result = runner.invoke(app, ["e2b-domain", "set", "e2b.dev", "--clear"])
    assert result.exit_code == 2


def test_domain_reports_a_refused_domain(monkeypatch):
    monkeypatch.setattr(admin_kai, "api_put", lambda *a, **k: _resp(422, {"detail": "the E2B domain must be one of"}))
    result = runner.invoke(app, ["e2b-domain", "set", "evil.example"])
    assert result.exit_code == 1
    assert "422" in result.output
