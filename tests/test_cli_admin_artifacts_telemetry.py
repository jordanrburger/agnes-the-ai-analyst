"""`agnes admin artifacts telemetry-headers set` — the value must never be
on argv (fix round 1, IMPORTANT 2). Hidden prompt on a terminal
(`typer.prompt(..., hide_input=True)`, same as `agnes admin sso
set-secret`), or one line read from stdin when piped.

Pure CLI-layer tests: `api_put`/`api_get`/`api_delete` are monkeypatched
directly, no server involved. `_read_headers_value` (the TTY-vs-pipe
decision) is tested both as a standalone unit (real `sys`, no `CliRunner`
stdin swapping to fight) and through the full command for the piped path.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import typer
from typer.testing import CliRunner

from cli.commands import admin_artifacts
from cli.commands.admin_artifacts import admin_artifacts_app

runner = CliRunner()


def _resp(status_code: int, json_body: dict | None = None) -> MagicMock:
    m = MagicMock()
    m.status_code = status_code
    m.json.return_value = json_body or {}
    m.text = ""
    return m


# ---------------------------------------------------------------------------
# _read_headers_value — unit, real sys (no CliRunner stdin swap involved)
# ---------------------------------------------------------------------------


def test_read_headers_value_uses_hidden_prompt_on_a_tty(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    prompt_calls = []

    def _fake_prompt(text, hide_input=False, **kw):
        prompt_calls.append((text, hide_input))
        return "Authorization=Bearer tok"

    monkeypatch.setattr(typer, "prompt", _fake_prompt)
    value = admin_artifacts._read_headers_value()
    assert value == "Authorization=Bearer tok"
    assert prompt_calls and prompt_calls[0][1] is True  # hide_input=True


def test_read_headers_value_reads_one_line_from_piped_stdin(monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdin", io.StringIO("Authorization=Bearer tok\nsecond line\n"))
    value = admin_artifacts._read_headers_value()
    assert value == "Authorization=Bearer tok"


# ---------------------------------------------------------------------------
# The full command — argv never carries the secret, piped path end to end
# ---------------------------------------------------------------------------


def test_set_has_no_value_option_on_argv():
    """The old `--value` flag must be gone entirely — it put the secret on
    argv, visible to `ps` and shell history."""
    result = runner.invoke(admin_artifacts_app, ["telemetry-headers", "set", "--value", "k=v"])
    assert result.exit_code != 0
    assert "no such option" in (result.output or "").lower()


def test_set_reads_from_piped_stdin_when_not_a_tty(monkeypatch):
    captured = {}

    def _fake_put(path, json=None, **kw):
        captured["path"] = path
        captured["json"] = json
        return _resp(204)

    monkeypatch.setattr("cli.commands.admin_artifacts.api_put", _fake_put)
    result = runner.invoke(admin_artifacts_app, ["telemetry-headers", "set"], input="Authorization=Bearer tok\n")
    assert result.exit_code == 0, result.output
    assert captured["path"] == "/api/admin/artifacts/usage-telemetry/headers"
    assert captured["json"] == {"value": "Authorization=Bearer tok"}
    # never printed back
    assert "Bearer tok" not in result.output


def test_set_rejects_empty_value(monkeypatch):
    result = runner.invoke(admin_artifacts_app, ["telemetry-headers", "set"], input="\n")
    assert result.exit_code != 0


def test_clear_still_works(monkeypatch):
    monkeypatch.setattr("cli.commands.admin_artifacts.api_delete", lambda path, **kw: _resp(204))
    result = runner.invoke(admin_artifacts_app, ["telemetry-headers", "clear"])
    assert result.exit_code == 0, result.output


def test_status_still_works(monkeypatch):
    monkeypatch.setattr("cli.commands.admin_artifacts.api_get", lambda path, **kw: _resp(200, {"has_value": True}))
    result = runner.invoke(admin_artifacts_app, ["telemetry-headers", "status"])
    assert result.exit_code == 0, result.output
    assert "has_value=True" in result.output
