import json

import httpx
import pytest

import cli.commands.init as init_mod
import cli.commands.onboard as onb
from cli.commands.onboard import onboard_app
from cli.lib.loopback import CapturedLogin
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

SERVER = "https://agnes.example.com"
GOOD_EXCHANGE = httpx.Response(200, json={"token": "fresh-pat", "email": "a@example.com"})


class FakeAgnes:
    def __init__(self):
        self.routes: dict[tuple[str, str], list] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method, path, *responses):
        self.routes[(method, path)] = list(responses)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        queue = self.routes.get((request.method, request.url.path))
        if not queue:
            return httpx.Response(404, json={"detail": "not found"})
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def paths(self):
        return [(r.method, r.url.path) for r in self.requests]


@pytest.fixture
def agnes(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("AGNES_SERVER", SERVER)
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    (tmp_path / "cfg").mkdir()
    fake = FakeAgnes()
    fake.cfg = tmp_path / "cfg"

    def fake_get_client(timeout=30.0):
        from cli.config import get_token

        token = get_token()
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.Client(
            base_url=SERVER, headers=headers, transport=httpx.MockTransport(fake.handler), timeout=timeout
        )

    def fake_unauthenticated_client(server_url, timeout=30.0):
        return httpx.Client(base_url=server_url, transport=httpx.MockTransport(fake.handler), timeout=timeout)

    monkeypatch.setattr("cli.client.get_client", fake_get_client)
    monkeypatch.setattr("cli.client.get_unauthenticated_client", fake_unauthenticated_client)
    monkeypatch.setattr(onb, "_bootstrap_token_path", lambda: tmp_path / "absent-bootstrap")
    return fake


@pytest.fixture(autouse=True)
def _contain_update_check_switch(monkeypatch):
    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)


@pytest.fixture
def steps(monkeypatch):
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
    monkeypatch.setattr(onb, "_mark_onboarded", lambda **kw: None)
    return calls


@pytest.fixture
def browser(monkeypatch):
    seen = {}

    def _capture(server_url, *, open_browser, timeout):
        seen["timeout"] = timeout
        seen["open_browser"] = open_browser
        print(f"Open this URL in your browser to continue:\n  {server_url}/cli/auth/start?port=1")
        return CapturedLogin(code="code-1", code_verifier="v" * 43)

    monkeypatch.setattr("cli.lib.loopback.capture_code_via_browser", _capture)
    return seen


def save_stale_token(agnes):
    (agnes.cfg / "token.json").write_text(
        json.dumps({"access_token": "stale-pat", "email": "a@example.com", "server": SERVER})
    )


def workspace(tmp_path):
    path = tmp_path / "ws"
    path.mkdir(exist_ok=True)
    return str(path)


def onboard(tmp_path, *flags):
    return runner.invoke(onboard_app, ["--workspace", workspace(tmp_path), "--server-url", SERVER, "--json", *flags])


def saved_token(agnes):
    return json.loads((agnes.cfg / "token.json").read_text())["access_token"]


def test_trust_prompt_is_never_shown_when_non_interactive(monkeypatch, tmp_path):
    monkeypatch.setattr(init_mod, "user_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(init_mod, "_stdin_is_interactive", lambda: True)
    monkeypatch.setattr(init_mod.typer, "confirm", lambda *a, **k: pytest.fail("prompted"))
    with init_mod.collect_trust_outcomes() as outcomes:
        init_mod._maybe_declare_marketplace_trust("agnes.example.com", None, SERVER, non_interactive=True)
    assert outcomes == [{"step": "marketplace-trust", "status": "skipped", "detail": "non-interactive"}]


def test_trust_prompt_is_never_shown_without_a_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(init_mod, "user_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(init_mod, "_stdin_is_interactive", lambda: False)
    monkeypatch.setattr(init_mod.typer, "confirm", lambda *a, **k: pytest.fail("prompted"))
    outcome = init_mod._maybe_declare_marketplace_trust("agnes.example.com", None, SERVER)
    assert (outcome["status"], outcome["detail"]) == ("skipped", "non-interactive")


def test_trust_prompt_still_asks_on_a_terminal_without_yes(monkeypatch, tmp_path):
    monkeypatch.setattr(init_mod, "user_settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr(init_mod, "_stdin_is_interactive", lambda: True)
    asked = []
    monkeypatch.setattr(init_mod.typer, "confirm", lambda *a, **k: asked.append(a) or False)
    outcome = init_mod._maybe_declare_marketplace_trust("agnes.example.com", None, SERVER)
    assert asked
    assert outcome["detail"] == "declined"


@pytest.mark.parametrize(
    "outcome",
    [("skipped", "non-interactive"), ("warning", "could not declare auto-mode trust: [WinError 233]")],
)
def test_step_init_reports_the_trust_outcome_as_a_row(monkeypatch, tmp_path, capsys, outcome):
    monkeypatch.setattr(onb, "_run_init", lambda **kw: init_mod._trust_outcome(*outcome))
    monkeypatch.setattr(onb, "is_initialized_workspace", lambda ws: False)
    rows = onb._step_init(tmp_path, server_url=SERVER, quiet=True, yes=True)
    trust = [r for r in rows if r["step"] == "marketplace-trust"]
    assert [(r["status"], r["detail"]) for r in trust] == [outcome]
    assert capsys.readouterr().err == ""


def test_run_init_forwards_yes(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr("cli.commands.init.init", lambda **kw: captured.update(kw))
    onb._run_init(workspace=tmp_path, server_url=SERVER, yes=True)
    assert captured["yes"] is True


@pytest.mark.parametrize("flags,expected", [(["--json"], True), (["--yes"], True), ([], False)])
def test_yes_is_forwarded_to_init(agnes, steps, tmp_path, flags, expected):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.Response(200, json={}))
    r = runner.invoke(onboard_app, ["--workspace", workspace(tmp_path), "--server-url", SERVER, *flags])
    assert r.exit_code == 0, r.output
    assert dict(steps)["init"]["yes"] is expected


@pytest.mark.parametrize("value,ok", [("29", False), ("30", True), ("3600", True), ("3601", False)])
def test_onboard_login_timeout_bounds(agnes, steps, browser, tmp_path, value, ok):
    agnes.on("POST", "/cli/auth/exchange", GOOD_EXCHANGE)
    r = onboard(tmp_path, "--login-timeout", value, "--no-browser")
    assert (r.exit_code == 0) is ok, r.output


@pytest.mark.parametrize("flags,expected", [([], 180), (["--login-timeout", "900"], 900)])
def test_onboard_hands_the_login_timeout_to_the_browser_flow(agnes, steps, browser, tmp_path, flags, expected):
    agnes.on("POST", "/cli/auth/exchange", GOOD_EXCHANGE)
    r = onboard(tmp_path, *flags)
    assert r.exit_code == 0, r.output
    assert browser["timeout"] == expected
    assert json.loads(r.stdout)["auth"] == "browser_login"


@pytest.mark.parametrize(
    "flags,exit_ok,timeout",
    [
        (["--login-timeout", "29"], False, None),
        (["--login-timeout", "3601"], False, None),
        (["--login-timeout", "600"], True, 600),
        ([], True, 180),
    ],
)
def test_auth_login_timeout(agnes, browser, flags, exit_ok, timeout):
    agnes.on("POST", "/cli/auth/exchange", GOOD_EXCHANGE)
    r = runner.invoke(app, ["auth", "login", "--server", SERVER, *flags])
    assert (r.exit_code == 0) is exit_ok, r.output
    assert browser.get("timeout") == timeout


def test_listener_announces_the_remaining_time(capsys):
    from cli.lib import loopback

    with pytest.raises(TimeoutError):
        loopback.capture_code_via_browser(SERVER, open_browser=False, timeout=1)
    assert "Waiting up to 1s" in capsys.readouterr().out


def test_valid_saved_token_is_reused(agnes, steps, tmp_path):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.Response(200, json={"caller_role": "analyst"}))
    r = onboard(tmp_path)
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["auth"] == "saved"
    assert saved_token(agnes) == "stale-pat"


def test_unreachable_server_keeps_the_saved_token(agnes, steps, tmp_path):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.ConnectError("refused"))
    r = onboard(tmp_path)
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["auth"] == "saved"


def test_rejected_saved_token_is_replaced_by_a_browser_sign_in(agnes, steps, browser, tmp_path):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.Response(401, json={"detail": "expired"}))
    agnes.on("POST", "/cli/auth/exchange", GOOD_EXCHANGE)
    r = onboard(tmp_path, "--login-timeout", "240")
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    assert body["auth"] == "relogin"
    assert any(s["step"] == "auth" and s["status"] == "ok" for s in body["steps"])
    assert browser["timeout"] == 240
    assert saved_token(agnes) == "fresh-pat"
    assert not (agnes.cfg / "token.json.rejected").exists()


def test_rejected_saved_token_without_a_browser_fails_the_auth_step(agnes, steps, tmp_path):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.Response(401, json={"detail": "expired"}))
    r = onboard(tmp_path, "--no-browser")
    assert r.exit_code != 0
    body = json.loads(r.stdout)
    assert any(s["step"] == "auth" and s["status"] == "failed" for s in body["steps"])
    assert not (agnes.cfg / "token.json").exists()
    status = runner.invoke(app, ["auth", "status", "--json"])
    assert json.loads(status.stdout)["signed_in"] is False


@pytest.mark.parametrize("probe,auth,token", [(401, "relogin", "fresh-pat"), (200, "saved", "stale-pat")])
def test_consumed_setup_code_still_verifies_the_saved_token(agnes, steps, browser, tmp_path, probe, auth, token):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.Response(probe, json={}))
    agnes.on("POST", "/cli/auth/exchange", httpx.Response(400, json={"detail": "used"}), GOOD_EXCHANGE)
    r = onboard(tmp_path, "--setup-code", "used-code")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["auth"] == auth
    assert saved_token(agnes) == token


def test_sign_in_url_goes_to_stderr_in_json_mode(agnes, steps, browser, tmp_path):
    agnes.on("POST", "/cli/auth/exchange", GOOD_EXCHANGE)
    r = onboard(tmp_path)
    assert r.exit_code == 0, r.output
    assert "/cli/auth/start" in r.stderr
    assert json.loads(r.stdout)["auth"] == "browser_login"


@pytest.fixture
def telemetry_env(agnes, steps, tmp_path, monkeypatch):
    from cli.clients import codex

    save_stale_token(agnes)
    (agnes.cfg / "config.yaml").write_text(f"server: {SERVER}\n")
    (tmp_path / "claude").mkdir()
    (tmp_path / "codex").mkdir()
    monkeypatch.setattr(codex, "_codex_cmd", lambda: ["/bin/true"])
    monkeypatch.setattr(codex, "_run", lambda *a, **k: None)
    agnes.on("GET", "/api/health/detailed", httpx.Response(200, json={}))
    agnes.on("GET", "/api/catalog/tables", httpx.Response(200, json=[]))
    return agnes


def telemetry_rows(r):
    return [s for s in json.loads(r.stdout)["steps"] if s["step"] == "telemetry"]


def test_telemetry_flag_mints_a_token_and_reports_each_client(telemetry_env, tmp_path):
    telemetry_env.on(
        "POST", "/auth/tokens/telemetry", httpx.Response(201, json={"token": "tel-1", "id": "7", "name": "t"})
    )
    r = onboard(tmp_path, "--telemetry")
    assert r.exit_code == 0, r.output
    rows = telemetry_rows(r)
    assert {row["detail"].split(":")[0] for row in rows} == {"claude-code", "codex"}
    assert all(row["status"] == "installed" for row in rows)
    assert json.loads((telemetry_env.cfg / "telemetry.json").read_text())["token"] == "tel-1"


def test_without_the_flag_telemetry_is_untouched(telemetry_env, tmp_path):
    r = onboard(tmp_path)
    assert r.exit_code == 0, r.output
    assert telemetry_rows(r) == []
    assert ("POST", "/auth/tokens/telemetry") not in telemetry_env.paths()


def test_telemetry_server_without_support_is_a_failed_row(telemetry_env, tmp_path):
    telemetry_env.on("POST", "/auth/tokens/telemetry", httpx.Response(501, json={}))
    r = onboard(tmp_path, "--telemetry")
    assert r.exit_code == 0, r.output
    body = json.loads(r.stdout)
    assert [row["status"] for row in telemetry_rows(r)] == ["failed"]
    assert body["steps"][-1]["step"] == "diagnose"
    assert body["overall"] == "degraded"


def test_telemetry_write_failure_is_a_failed_row_and_the_run_continues(telemetry_env, tmp_path, monkeypatch):
    telemetry_env.on(
        "POST", "/auth/tokens/telemetry", httpx.Response(201, json={"token": "tel-1", "id": "7", "name": "t"})
    )

    def _boom(record):
        raise OSError("disk full")

    monkeypatch.setattr("cli.lib.telemetry_token.save", _boom)
    r = onboard(tmp_path, "--telemetry")
    assert r.exit_code == 0, r.output
    rows = telemetry_rows(r)
    assert [row["status"] for row in rows] == ["failed"]
    assert "disk full" in rows[0]["detail"]
    assert json.loads(r.stdout)["steps"][-1]["step"] == "diagnose"


def test_telemetry_with_no_client_configured_fails_the_step(telemetry_env, tmp_path, monkeypatch):
    from cli.clients import codex

    monkeypatch.setattr(codex, "_codex_cmd", lambda: None)
    monkeypatch.setattr("cli.commands.refresh_marketplace._claude_base_cmd", lambda: None)
    (tmp_path / "claude").rmdir()
    telemetry_env.on(
        "POST", "/auth/tokens/telemetry", httpx.Response(201, json={"token": "tel-1", "id": "7", "name": "t"})
    )
    r = onboard(tmp_path, "--telemetry")
    assert r.exit_code == 0, r.output
    assert [row["status"] for row in telemetry_rows(r)] == ["failed"]
    assert json.loads(r.stdout)["overall"] != "ok"


def global_report(mcp_status):
    return json.dumps(
        {
            "report": [
                {"stage": "mcp", "status": mcp_status, "detail": "agnes MCP entry missing"},
                {"stage": "mcp_server", "status": "installed", "detail": ""},
            ]
        }
    )


@pytest.mark.parametrize("mcp_status,rc,exit_code,overall", [("error", 1, 1, "failed"), ("installed", 0, 0, "ok")])
def test_onboard_fails_when_the_global_mcp_stage_is_broken(
    agnes, steps, monkeypatch, tmp_path, mcp_status, rc, exit_code, overall
):
    save_stale_token(agnes)
    agnes.on("GET", "/api/health/detailed", httpx.Response(200, json={}))
    monkeypatch.setattr(onb, "_run_cli", lambda args, **kw: (rc, global_report(mcp_status)))
    r = onboard(tmp_path, "--client", "claude-code", "--client", "codex")
    assert r.exit_code == exit_code
    body = json.loads(r.stdout)
    assert body["overall"] == overall
    row = next(s for s in body["steps"] if s["step"] == "global")
    assert row["status"] == ("error" if exit_code else "ok")


def test_a_server_that_requires_telemetry_enables_it_without_the_flag(telemetry_env, tmp_path):
    telemetry_env.on("GET", "/api/me", httpx.Response(200, json={"telemetry": {"required": True}}))
    telemetry_env.on(
        "POST", "/auth/tokens/telemetry", httpx.Response(201, json={"token": "tel-2", "id": "8", "name": "t"})
    )
    r = onboard(tmp_path)
    assert r.exit_code == 0, r.output
    rows = telemetry_rows(r)
    assert rows[0]["status"] == "notice"
    assert all(row["status"] == "installed" for row in rows[1:]) and len(rows) == 3
    assert json.loads((telemetry_env.cfg / "telemetry.json").read_text())["token"] == "tel-2"


def test_a_server_that_does_not_require_telemetry_leaves_it_untouched(telemetry_env, tmp_path):
    telemetry_env.on("GET", "/api/me", httpx.Response(200, json={"telemetry": {"required": False}}))
    r = onboard(tmp_path)
    assert r.exit_code == 0, r.output
    assert telemetry_rows(r) == []
    assert ("POST", "/auth/tokens/telemetry") not in telemetry_env.paths()
