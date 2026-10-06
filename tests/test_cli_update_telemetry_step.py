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
        grants["claude-code"] = telemetry_setup.apply_claude(SERVER, force=False)["grant"]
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
    row = _run()
    assert row["status"] == "warning"
    assert "claude-code=no_token" in row["detail"]
    assert "helper refuses" in row["detail"]
    assert SERVER in row["detail"]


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
