"""`agnes admin telemetry otlp-headers set|clear|status` — the OTLP trace
collector's vault headers. The value never travels on argv: a hidden prompt
on a terminal, one line from stdin when piped."""

from __future__ import annotations

import io
from unittest.mock import MagicMock

import typer

from cli.commands import admin_usage
from cli.commands.admin_usage import app
from tests._cli import CliRunner

runner = CliRunner()


def _resp(status_code: int, json_body: dict | None = None) -> MagicMock:
    m = MagicMock()
    m.status_code = status_code
    m.json.return_value = json_body or {}
    m.text = ""
    return m


def test_the_value_is_read_through_a_hidden_prompt_on_a_tty(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    calls = []

    def _prompt(text, hide_input=False, **kw):
        calls.append(hide_input)
        return "Authorization=Bearer tok"

    monkeypatch.setattr(typer, "prompt", _prompt)
    assert admin_usage._read_otlp_headers_value() == "Authorization=Bearer tok"
    assert calls == [True]


def test_the_value_is_one_line_of_piped_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdin", io.StringIO("Authorization=Bearer tok\nsecond\n"))
    assert admin_usage._read_otlp_headers_value() == "Authorization=Bearer tok"


def test_set_puts_the_piped_value(monkeypatch):
    captured = {}

    def _put(path, json=None, **kw):
        captured.update(path=path, json=json)
        return _resp(204)

    monkeypatch.setattr(admin_usage, "api_put", _put)
    monkeypatch.setattr(admin_usage, "_read_otlp_headers_value", lambda: "Authorization=Bearer tok")
    result = runner.invoke(app, ["otlp-headers", "set"])
    assert result.exit_code == 0, result.output
    assert captured == {"path": "/api/admin/observability/otlp-headers", "json": {"value": "Authorization=Bearer tok"}}
    assert "Bearer tok" not in result.output


def test_set_refuses_an_empty_value(monkeypatch):
    monkeypatch.setattr(admin_usage, "_read_otlp_headers_value", lambda: "")
    monkeypatch.setattr(admin_usage, "api_put", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    result = runner.invoke(app, ["otlp-headers", "set"])
    assert result.exit_code == 2


def test_set_reports_a_refused_value(monkeypatch):
    refused = _resp(422, {"detail": "invalid auth header"})
    monkeypatch.setattr(admin_usage, "api_put", lambda *a, **k: refused)
    monkeypatch.setattr(admin_usage, "_read_otlp_headers_value", lambda: "bad key=v")
    result = runner.invoke(app, ["otlp-headers", "set"])
    assert result.exit_code == 1
    assert "422" in result.output


def test_clear_deletes(monkeypatch):
    paths = []
    monkeypatch.setattr(admin_usage, "api_delete", lambda path, **kw: paths.append(path) or _resp(204))
    result = runner.invoke(app, ["otlp-headers", "clear"])
    assert result.exit_code == 0, result.output
    assert paths == ["/api/admin/observability/otlp-headers"]


def test_status_prints_presence_only(monkeypatch):
    monkeypatch.setattr(admin_usage, "api_get", lambda path, **kw: _resp(200, {"has_value": True}))
    result = runner.invoke(app, ["otlp-headers", "status"])
    assert result.exit_code == 0, result.output
    assert "has_value=True" in result.output


def test_an_unknown_action_is_refused():
    result = runner.invoke(app, ["otlp-headers", "rotate"])
    assert result.exit_code == 2


# -- `otlp-test` / `otlp-status` (TEAG-176) ---------------------------------


def test_otlp_test_posts_and_reports_success(monkeypatch):
    paths = []
    ok = _resp(200, {"ok": True, "status_code": 200, "error": None, "duration_ms": 12, "endpoint_host": "c.example"})
    monkeypatch.setattr(admin_usage, "api_post", lambda path, **kw: paths.append(path) or ok)
    result = runner.invoke(app, ["otlp-test"])
    assert result.exit_code == 0, result.output
    assert paths == ["/api/admin/observability/otlp-test"]
    assert "c.example accepted" in result.output


def test_otlp_test_exits_1_when_the_collector_refused(monkeypatch):
    refused = _resp(
        200, {"ok": False, "status_code": 401, "error": "the collector answered HTTP 401", "duration_ms": 5}
    )
    monkeypatch.setattr(admin_usage, "api_post", lambda path, **kw: refused)
    result = runner.invoke(app, ["otlp-test"])
    assert result.exit_code == 1
    assert "HTTP 401" in result.output


def test_otlp_status_prints_the_policy_summary(monkeypatch):
    body = {
        "source": "instance",
        "endpoint_host": "c.example",
        "endpoint_refused": False,
        "endpoint_pinned": True,
        "headers_set": True,
        "headers_valid": True,
        "content_export": {
            "mode": "off",
            "requested_mode": "full",
            "placement": "",
            "approved_by": "",
            "approved_at": "",
            "basis_recorded": False,
            "workloads": [],
            "warnings": ["content export requested without a recorded basis; exporting sizes only"],
        },
    }
    monkeypatch.setattr(admin_usage, "api_get", lambda path, **kw: _resp(200, body))
    result = runner.invoke(app, ["otlp-status"])
    assert result.exit_code == 0, result.output
    assert "source=instance endpoint_host=c.example" in result.output
    assert "endpoint_pinned=True" in result.output
    assert "mode=off requested_mode=full" in result.output
    assert "warning: content export requested" in result.output
