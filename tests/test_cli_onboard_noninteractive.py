import json

import pytest

import cli.commands.init as init_mod
import cli.commands.onboard as onb
from cli.commands.onboard import onboard_app
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

SERVER = "https://agnes.example.com"


@pytest.fixture(autouse=True)
def _contain_update_check_switch(monkeypatch):
    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)


@pytest.fixture
def stubbed(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def _step(name):
        def _fn(*_a, **kw):
            calls.append((name, kw))
            return {"step": name, "status": "ok", "detail": "stub"}

        return _fn

    def _init(*_a, **kw):
        calls.append(("init", kw))
        return [{"step": "init", "status": "ok", "detail": "stub"}]

    monkeypatch.setattr(onb, "_step_init", _init)
    for name in ("catalog", "preflight", "marketplace", "diagnose"):
        monkeypatch.setattr(onb, f"_step_{name}", _step(name))
    monkeypatch.setattr(onb, "_fetch_connectors", list)
    monkeypatch.setattr(onb, "_resolve_server_url", lambda explicit: explicit or SERVER)
    monkeypatch.setattr(onb, "_mark_onboarded", lambda **kw: None)
    monkeypatch.setattr(onb, "_resolve_onboard_credential", lambda **kw: onb.AUTH_SAVED)
    return calls


def test_trust_prompt_is_never_shown_when_non_interactive(monkeypatch, tmp_path):
    monkeypatch.setattr(init_mod, "user_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(init_mod, "_stdin_is_interactive", lambda: True)

    def _boom(*a, **k):
        raise AssertionError("prompted")

    monkeypatch.setattr(init_mod.typer, "confirm", _boom)
    with init_mod.collect_trust_outcomes() as outcomes:
        init_mod._maybe_declare_marketplace_trust("agnes.example.com", None, SERVER, non_interactive=True)
    assert outcomes == [{"step": "marketplace-trust", "status": "skipped", "detail": "non-interactive"}]


def test_trust_prompt_is_never_shown_without_a_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(init_mod, "user_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(init_mod, "_stdin_is_interactive", lambda: False)
    monkeypatch.setattr(init_mod.typer, "confirm", lambda *a, **k: pytest.fail("prompted"))
    outcome = init_mod._maybe_declare_marketplace_trust("agnes.example.com", None, SERVER)
    assert outcome["status"] == "skipped"
    assert outcome["detail"] == "non-interactive"


def test_trust_prompt_still_asks_on_a_terminal_without_yes(monkeypatch, tmp_path):
    monkeypatch.setattr(init_mod, "user_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(init_mod, "_stdin_is_interactive", lambda: True)
    asked = []
    monkeypatch.setattr(init_mod.typer, "confirm", lambda *a, **k: asked.append(a) or False)
    outcome = init_mod._maybe_declare_marketplace_trust("agnes.example.com", None, SERVER)
    assert asked
    assert outcome["detail"] == "declined"


def test_step_init_reports_the_trust_outcome_as_a_row(monkeypatch, tmp_path):
    def _fake_run_init(**kw):
        init_mod._trust_outcome("skipped", "non-interactive")

    monkeypatch.setattr(onb, "_run_init", _fake_run_init)
    monkeypatch.setattr(onb, "is_initialized_workspace", lambda ws: False)
    rows = onb._step_init(tmp_path, server_url=SERVER, quiet=True, yes=True)
    assert {"step": "marketplace-trust", "status": "skipped", "detail": "non-interactive"} in rows


def test_step_init_reports_a_trust_failure_as_a_warning_row(monkeypatch, tmp_path, capsys):
    def _fake_run_init(**kw):
        init_mod._trust_outcome("warning", "could not declare auto-mode trust: [WinError 233]")

    monkeypatch.setattr(onb, "_run_init", _fake_run_init)
    monkeypatch.setattr(onb, "is_initialized_workspace", lambda ws: False)
    rows = onb._step_init(tmp_path, server_url=SERVER, quiet=True)
    trust = [r for r in rows if r["step"] == "marketplace-trust"]
    assert trust[0]["status"] == "warning"
    assert "WinError 233" in trust[0]["detail"]
    assert capsys.readouterr().err == ""


def test_run_init_forwards_yes(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr("cli.commands.init.init", lambda **kw: captured.update(kw))
    onb._run_init(workspace=tmp_path, server_url=SERVER, yes=True)
    assert captured["yes"] is True


@pytest.mark.parametrize(
    "flags,expected",
    [(["--json"], True), (["--yes"], True), ([], False)],
)
def test_yes_is_forwarded_to_init(stubbed, tmp_path, flags, expected):
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), *flags])
    assert r.exit_code == 0, r.output
    assert dict(stubbed)["init"]["yes"] is expected


@pytest.mark.parametrize("value,ok", [("29", False), ("30", True), ("3600", True), ("3601", False)])
def test_onboard_login_timeout_bounds(stubbed, tmp_path, value, ok):
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--login-timeout", value])
    assert (r.exit_code == 0) is ok, r.output


def test_onboard_plumbs_login_timeout_to_credential_resolution(monkeypatch, stubbed, tmp_path):
    seen = {}

    def _resolve(**kw):
        seen.update(kw)
        return onb.AUTH_SAVED

    monkeypatch.setattr(onb, "_resolve_onboard_credential", _resolve)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--login-timeout", "900"])
    assert r.exit_code == 0, r.output
    assert seen["login_timeout"] == 900


def test_login_default_timeout_is_180(stubbed, tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(onb, "_resolve_onboard_credential", lambda **kw: seen.update(kw) or onb.AUTH_SAVED)
    runner.invoke(onboard_app, ["--workspace", str(tmp_path)])
    assert seen["login_timeout"] == 180


@pytest.mark.parametrize("value,ok", [("29", False), ("30", True), ("3601", False)])
def test_auth_login_timeout_bounds(monkeypatch, value, ok):
    monkeypatch.setattr("cli.commands.auth._require_server", lambda s: SERVER)
    monkeypatch.setattr(
        "cli.commands.auth.browser_login", lambda *a, **k: {"email": "a@example.com", "expires_at": None}
    )
    monkeypatch.setattr("cli.commands.auth._persist_server", lambda *a, **k: None)
    r = runner.invoke(app, ["auth", "login", "--login-timeout", value])
    assert (r.exit_code == 0) is ok, r.output


def test_auth_login_plumbs_login_timeout(monkeypatch):
    seen = {}
    monkeypatch.setattr("cli.commands.auth._require_server", lambda s: SERVER)

    def _login(server_url, **kw):
        seen.update(kw)
        return {"email": "a@example.com", "expires_at": None}

    monkeypatch.setattr("cli.commands.auth.browser_login", _login)
    monkeypatch.setattr("cli.commands.auth._persist_server", lambda *a, **k: None)
    r = runner.invoke(app, ["auth", "login", "--login-timeout", "600"])
    assert r.exit_code == 0, r.output
    assert seen["login_timeout"] == 600


def test_browser_login_hands_the_timeout_to_the_listener(monkeypatch):
    import typer

    from cli.commands.auth import browser_login

    seen = {}

    def _capture(server_url, *, open_browser, timeout):
        seen["timeout"] = timeout
        raise TimeoutError("x")

    monkeypatch.setattr("cli.lib.loopback.capture_code_via_browser", _capture)
    with pytest.raises(typer.Exit):
        browser_login(SERVER, no_browser=True, login_timeout=777)
    assert seen["timeout"] == 777


def test_listener_announces_the_remaining_time(capsys):
    from cli.lib import loopback

    with pytest.raises(TimeoutError):
        loopback.capture_code_via_browser(SERVER, open_browser=False, timeout=1)
    assert "Waiting up to 1s" in capsys.readouterr().out


@pytest.fixture
def saved_token(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    (tmp_path / "token.json").write_text(
        json.dumps({"access_token": "pat", "email": "a@example.com", "server": SERVER})
    )
    monkeypatch.setattr(onb, "_bootstrap_token_path", lambda: tmp_path / "absent")
    return tmp_path


def test_valid_saved_token_is_reused(monkeypatch, saved_token):
    monkeypatch.setattr(onb, "_saved_credential_verdict", lambda server: True)
    source = onb._resolve_onboard_credential(setup_code=None, server_url=SERVER, quiet=True)
    assert source == onb.AUTH_SAVED
    assert (saved_token / "token.json").exists()


def test_unverifiable_saved_token_is_reused(monkeypatch, saved_token):
    monkeypatch.setattr(onb, "_saved_credential_verdict", lambda server: None)
    source = onb._resolve_onboard_credential(setup_code=None, server_url=SERVER, quiet=True)
    assert source == onb.AUTH_SAVED


def test_rejected_saved_token_is_moved_aside_and_login_runs(monkeypatch, saved_token):
    monkeypatch.setattr(onb, "_saved_credential_verdict", lambda server: False)
    seen = {}
    monkeypatch.setattr(
        "cli.commands.auth.browser_login",
        lambda server_url, **kw: seen.update(kw) or {"email": "a@example.com"},
    )
    source = onb._resolve_onboard_credential(setup_code=None, server_url=SERVER, quiet=True, login_timeout=240)
    assert source == onb.AUTH_RELOGIN
    assert seen["login_timeout"] == 240
    assert not (saved_token / "token.json").exists()
    assert not (saved_token / "token.json.rejected").exists()


def test_relogin_is_reported_as_an_auth_row(monkeypatch, stubbed, tmp_path):
    monkeypatch.setattr(onb, "_resolve_onboard_credential", lambda **kw: onb.AUTH_RELOGIN)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json"])
    assert r.exit_code == 0, r.output
    rows = [s for s in json.loads(r.stdout)["steps"] if s["step"] == "auth"]
    assert rows == [{"step": "auth", "status": "ok", "detail": "stored token rejected by the server, signed in again"}]


def test_rejected_saved_token_without_a_browser_fails(monkeypatch, saved_token):
    monkeypatch.setattr(onb, "_saved_credential_verdict", lambda server: False)
    with pytest.raises(onb.CredentialRejected) as exc:
        onb._resolve_onboard_credential(setup_code=None, server_url=SERVER, quiet=True, no_browser=True)
    assert exc.value.args
    assert (saved_token / "token.json").exists()


def test_onboard_exits_non_zero_with_a_failed_auth_row(monkeypatch, stubbed, tmp_path):
    def _reject(**kw):
        raise onb.CredentialRejected("rejected the saved token (401)")

    monkeypatch.setattr(onb, "_resolve_onboard_credential", _reject)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json"])
    assert r.exit_code != 0
    assert "rejected the saved token (401)" in r.stdout
    assert '"auth"' in r.stdout


def test_saved_credential_verdict_uses_the_doctor_probe(monkeypatch):
    monkeypatch.setattr("cli.commands.doctor.api_get", lambda path: type("R", (), {"status_code": 401})())
    assert onb._saved_credential_verdict(SERVER) is False


class _Rows:
    def __init__(self):
        self.calls = []

    def __call__(self, targets, *, force, replace, as_json):
        self.calls.append((targets, force, replace, as_json))
        return (
            [
                {"stage": "claude-code", "status": "installed", "detail": "wrote settings", "grant": {}},
                {"stage": "codex", "status": "error", "detail": "no codex", "grant": None},
            ],
            "trailer",
            False,
        )


def test_telemetry_flag_adds_telemetry_rows(monkeypatch, stubbed, tmp_path):
    fake = _Rows()
    monkeypatch.setattr("cli.commands.telemetry.enable_telemetry", fake)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json", "--telemetry"])
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    rows = [s for s in body["steps"] if s["step"] == "telemetry"]
    assert [x["status"] for x in rows] == ["installed", "failed"]
    assert rows[0]["detail"] == "claude-code: wrote settings"
    assert fake.calls == [(["claude-code", "codex"], False, False, None)]
    assert body["overall"] == "degraded"


def test_without_the_flag_telemetry_is_untouched(monkeypatch, stubbed, tmp_path):
    fake = _Rows()
    monkeypatch.setattr("cli.commands.telemetry.enable_telemetry", fake)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json"])
    assert r.exit_code == 0, r.output
    assert fake.calls == []
    assert not [s for s in json.loads(r.stdout)["steps"] if s["step"] == "telemetry"]


def test_telemetry_failure_is_a_failed_row_not_a_crash(monkeypatch, stubbed, tmp_path):
    from cli.commands.telemetry import TelemetryFailure

    def _raise(*a, **k):
        raise TelemetryFailure("this server does not support session telemetry", "telemetry")

    monkeypatch.setattr("cli.commands.telemetry.enable_telemetry", _raise)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json", "--telemetry"])
    assert r.exit_code == 0, r.output
    rows = [s for s in json.loads(r.stdout)["steps"] if s["step"] == "telemetry"]
    assert rows == [
        {"step": "telemetry", "status": "failed", "detail": "this server does not support session telemetry"}
    ]


def _global_report(mcp_status):
    return json.dumps(
        {
            "report": [
                {"stage": "mcp", "status": mcp_status, "detail": "agnes MCP entry missing; run claude mcp add"},
                {"stage": "mcp_server", "status": "installed", "detail": ""},
            ]
        }
    )


def test_global_step_turns_a_broken_mcp_stage_into_an_error_row(monkeypatch, tmp_path):
    monkeypatch.setattr(onb, "_run_cli", lambda args, **kw: (1, _global_report("error")))
    row = onb._step_global(clients=["claude-code", "codex"], workspace=tmp_path)
    assert row["status"] == "error"
    assert "mcp: agnes MCP entry missing" in row["detail"]


def test_global_step_ok_when_the_stages_are_fine(monkeypatch, tmp_path):
    monkeypatch.setattr(onb, "_run_cli", lambda args, **kw: (0, _global_report("installed")))
    assert onb._step_global(clients=["claude-code", "codex"], workspace=tmp_path)["status"] == "ok"


def test_onboard_fails_when_the_global_mcp_stage_is_broken(monkeypatch, stubbed, tmp_path):
    monkeypatch.setattr(onb, "_run_cli", lambda args, **kw: (1, _global_report("error")))
    r = runner.invoke(
        onboard_app, ["--workspace", str(tmp_path), "--json", "--client", "claude-code", "--client", "codex"]
    )
    assert r.exit_code == 1
    body = json.loads(r.stdout)
    assert body["overall"] == "failed"
    row = next(s for s in body["steps"] if s["step"] == "global")
    assert row["status"] == "error"
    assert "agnes MCP entry missing" in row["detail"]


def test_setup_code_retry_with_a_revoked_saved_token_signs_in_again(monkeypatch, saved_token):
    from cli.commands.auth import ExchangeCodeError

    def _consumed(*a, **k):
        raise ExchangeCodeError("used", status_code=400)

    monkeypatch.setattr("cli.commands.auth.exchange_cli_auth_code", _consumed)
    monkeypatch.setattr(onb, "_saved_credential_verdict", lambda server: False)
    calls = []
    monkeypatch.setattr("cli.commands.auth.browser_login", lambda server_url, **kw: calls.append(kw) or {})
    source = onb._resolve_onboard_credential(setup_code="used-code", server_url=SERVER, quiet=True)
    assert source == onb.AUTH_RELOGIN
    assert calls
    assert not (saved_token / "token.json").exists()


def test_setup_code_retry_with_a_revoked_saved_token_and_no_browser_fails(monkeypatch, saved_token):
    from cli.commands.auth import ExchangeCodeError

    def _consumed(*a, **k):
        raise ExchangeCodeError("used", status_code=400)

    monkeypatch.setattr("cli.commands.auth.exchange_cli_auth_code", _consumed)
    monkeypatch.setattr(onb, "_saved_credential_verdict", lambda server: False)
    with pytest.raises(onb.CredentialRejected):
        onb._resolve_onboard_credential(setup_code="used-code", server_url=SERVER, quiet=True, no_browser=True)


def test_sign_in_output_goes_to_stderr_in_json_mode(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(onb, "_bootstrap_token_path", lambda: tmp_path / "absent")
    monkeypatch.setattr(onb, "_saved_credential_email_for", lambda server: None)

    def _login(server_url, **kw):
        print("Open this URL in your browser to continue: https://x")
        return {}

    monkeypatch.setattr("cli.commands.auth.browser_login", _login)
    onb._resolve_onboard_credential(setup_code=None, server_url=SERVER, quiet=True)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "https://x" in captured.err


def test_telemetry_oserror_is_a_failed_row_and_the_run_continues(monkeypatch, stubbed, tmp_path):
    def _boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("cli.commands.telemetry.enable_telemetry", _boom)
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json", "--telemetry"])
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    row = next(s for s in body["steps"] if s["step"] == "telemetry")
    assert row["status"] == "failed"
    assert "disk full" in row["detail"]
    assert [s["step"] for s in body["steps"]][-1] == "diagnose"


def test_telemetry_with_no_client_configured_fails_the_step(monkeypatch, stubbed, tmp_path):
    report = [
        {"stage": "claude-code", "status": "not_installed", "detail": "Claude Code not detected", "grant": None},
        {"stage": "codex", "status": "skipped", "detail": "profile", "grant": None},
    ]
    monkeypatch.setattr("cli.commands.telemetry.enable_telemetry", lambda *a, **k: (report, "", False))
    r = runner.invoke(onboard_app, ["--workspace", str(tmp_path), "--json", "--telemetry"])
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    rows = [s for s in body["steps"] if s["step"] == "telemetry"]
    assert [x["status"] for x in rows] == ["failed"]
    assert "Claude Code not detected" in rows[0]["detail"]
    assert body["overall"] != "ok"
