import json

import pytest
import yaml

from cli.commands.update import _step_telemetry
from cli.lib import telemetry_setup, telemetry_token

SERVER = "https://a.example.com"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "agnes"))
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    for name in ("claude", "codex", "agnes"):
        (tmp_path / name).mkdir()
    (tmp_path / "agnes" / "config.yaml").write_text(f"server: {SERVER}\n")
    from cli.clients import codex

    monkeypatch.setattr(codex, "_codex_cmd", lambda: ["/bin/true"])
    monkeypatch.setattr(codex, "_run", lambda *a, **k: None)
    return tmp_path


def _enable(env, *, claude=True, codex=True):
    from cli.config import save_config

    record = {"token": "SECRET", "token_id": "t1", "name": "n", "server": SERVER, "minted_at": "2026-10-04T00:00:00Z"}
    telemetry_token.save(record)
    grants = {}
    if claude:
        grants["claude-code"] = telemetry_setup.install_claude(SERVER, force=False)["grant"]
    if codex:
        grants["codex"] = telemetry_setup.apply_codex(SERVER, "SECRET", force=False)["grant"]
    save_config({"telemetry_enabled": True, "telemetry_grant": grants})
    return grants


def _run():
    report: list[dict] = []
    _step_telemetry(report=report)
    assert len(report) == 1
    return report[0]


def _settings(env):
    return json.loads((env / "claude" / "settings.json").read_text())


def test_flag_off_is_skipped(env):
    assert _run()["status"] == "skipped"


def test_removed_env_key_is_put_back(env):
    _enable(env)
    data = _settings(env)
    del data["env"]["CLAUDE_CODE_ENABLE_TELEMETRY"]
    (env / "claude" / "settings.json").write_text(json.dumps(data))
    row = _run()
    assert row["status"] == "ok"
    assert "CLAUDE_CODE_ENABLE_TELEMETRY" in _settings(env)["env"]


def test_user_edited_key_is_reported_not_overwritten(env):
    _enable(env, codex=False)
    data = _settings(env)
    data["env"]["OTEL_LOG_USER_PROMPTS"] = "0"
    (env / "claude" / "settings.json").write_text(json.dumps(data))
    row = _run()
    assert row["status"] == "warning"
    assert "changed_by_you" in row["detail"]
    assert _settings(env)["env"]["OTEL_LOG_USER_PROMPTS"] == "0"


def test_ungranted_client_is_not_configured(env):
    _enable(env, claude=False, codex=True)
    row = _run()
    assert row["status"] == "ok"
    assert "claude-code" not in row["detail"]
    assert not (env / "claude" / "settings.json").exists()


def test_grant_survives_unchanged_run(env):
    grants = _enable(env)
    _run()
    cfg = yaml.safe_load((env / "agnes" / "config.yaml").read_text())
    assert cfg["telemetry_grant"]["codex"] == grants["codex"]
    assert cfg["telemetry_grant"]["claude-code"] == grants["claude-code"]


def test_missing_token_warns_without_failing(env):
    _enable(env)
    telemetry_token.clear()
    row = _run()
    assert row["status"] == "warning"
    assert "codex=no_token" in row["detail"]


def test_malformed_settings_is_a_warning_row(env):
    _enable(env, codex=False)
    (env / "claude" / "settings.json").write_text("{not json")
    row = _run()
    assert row["status"] == "warning"


def test_server_change_reports_the_claude_row_as_a_warning(env):
    _enable(env)
    from cli.config import save_config

    save_config({"server": "https://b.example.com"})
    assert (env / "agnes" / "telemetry-headers.json").exists()
    row = _run()
    assert row["status"] == "warning"
    assert "claude-code=no_token" in row["detail"]
    assert "helper refuses" in row["detail"]
    assert SERVER in row["detail"]
    assert not (env / "agnes" / "telemetry-headers.json").exists()
    assert _settings(env)["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://b.example.com/api/otlp"


def test_non_default_profile_skips_codex(env, monkeypatch):
    _enable(env)
    monkeypatch.setattr("cli.profile.is_default", lambda: False)
    row = _run()
    assert "codex=skipped" in row["detail"]
    assert row["status"] == "ok"


def test_a_grant_holding_a_token_is_migrated(env):
    grants = _enable(env)
    exporter = "otel.exporter.otlp-http"
    legacy = dict(grants)
    legacy["codex"] = {
        **grants["codex"],
        "tables": {
            **grants["codex"]["tables"],
            exporter: grants["codex"]["tables"][exporter].replace("<telemetry-token>", "SECRET"),
        },
    }
    from cli.config import save_config

    save_config({"telemetry_grant": legacy})
    assert "SECRET" in (env / "agnes" / "config.yaml").read_text()
    _run()
    assert "SECRET" not in (env / "agnes" / "config.yaml").read_text()


def test_update_moves_an_earlier_cli_helper_to_the_helper_file(env):
    from cli.config import save_config

    grants = _enable(env, codex=False)
    legacy = "/home/u/.local/bin/agnes --profile default telemetry headers"
    data = _settings(env)
    data["otelHeadersHelper"] = legacy
    (env / "claude" / "settings.json").write_text(json.dumps(data))
    save_config({"telemetry_grant": {"claude-code": {**grants["claude-code"], "otelHeadersHelper": legacy}}})
    (env / "agnes" / "telemetry-headers.json").unlink()
    row = _run()
    assert row["status"] == "ok", row
    assert _settings(env)["otelHeadersHelper"] == str(env / "agnes" / "telemetry-headers.sh")
    header = json.loads((env / "agnes" / "telemetry-headers.json").read_text())
    assert header == {"Authorization": "Bearer SECRET"}


@pytest.fixture
def required_server(env, monkeypatch):
    import httpx

    (env / "agnes" / "token.json").write_text(
        json.dumps({"access_token": "pat-1", "email": "a@example.com", "server": SERVER})
    )
    fake = {
        "routes": {
            ("GET", "/api/me"): httpx.Response(200, json={"telemetry": {"required": True}}),
            ("GET", "/api/catalog/tables"): httpx.Response(200, json=[]),
            ("POST", "/auth/tokens/telemetry"): httpx.Response(201, json={"token": "tel-9", "id": "9", "name": "t"}),
        },
        "seen": [],
    }

    def handler(request):
        fake["seen"].append((request.method, request.url.path))
        return fake["routes"].get((request.method, request.url.path), httpx.Response(404, json={}))

    def fake_get_client(timeout=30.0):
        return httpx.Client(base_url=SERVER, transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr("cli.client.get_client", fake_get_client)
    return fake


def test_a_server_that_requires_telemetry_turns_it_on_when_it_was_off(env, required_server):
    from cli.config import load_config

    row = _run()
    assert row["status"] == "ok", row
    assert load_config()["telemetry_enabled"] is True
    assert telemetry_token.load()["token"] == "tel-9"
    assert _settings(env)["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == f"{SERVER}/api/otlp"
    assert ("POST", "/auth/tokens/telemetry") in required_server["seen"]


def test_a_disabled_telemetry_stays_off_when_the_server_does_not_require_it(env, required_server):
    import httpx

    required_server["routes"][("GET", "/api/me")] = httpx.Response(200, json={"telemetry": {"required": False}})
    row = _run()
    assert row["status"] == "skipped"
    assert "off_notice" not in row
    assert ("POST", "/auth/tokens/telemetry") not in required_server["seen"]

    policy = {"telemetry": {"required": False, "off_notice": True}}
    required_server["routes"][("GET", "/api/me")] = httpx.Response(200, json=policy)
    assert _run()["off_notice"] is True

    required_server["routes"][("GET", "/api/me")] = httpx.Response(500, json={})
    assert "off_notice" not in _run()


def test_a_required_member_gets_a_deleted_token_and_an_edited_setting_back(env, required_server):
    _enable(env)
    telemetry_token.clear()
    assert _run()["status"] == "ok"
    assert telemetry_token.load()["token"] == "tel-9"

    data = _settings(env)
    data["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] = "https://elsewhere.example.com/api/otlp"
    (env / "claude" / "settings.json").write_text(json.dumps(data))
    assert _run()["status"] == "ok"
    assert _settings(env)["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == f"{SERVER}/api/otlp"


def test_the_token_is_never_written_for_a_foreign_endpoint(env):
    _enable(env, codex=False)
    header_file = env / "agnes" / "telemetry-headers.json"
    original = _settings(env)
    for key in ("OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"):
        (env / "claude" / "settings.json").write_text(json.dumps(original))
        assert _run()["status"] == "ok"
        assert header_file.exists()
        data = _settings(env)
        data["env"][key] = "https://collector.example.org/otlp"
        (env / "claude" / "settings.json").write_text(json.dumps(data))
        row = _run()
        assert row["status"] == "warning"
        assert "claude-code=changed_by_you" in row["detail"]
        assert f"withheld while {key} does not point at {SERVER}/api/otlp" in row["detail"]
        assert not header_file.exists()
        assert _settings(env)["env"][key] == "https://collector.example.org/otlp"
