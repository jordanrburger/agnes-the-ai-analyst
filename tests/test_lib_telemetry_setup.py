import json
import stat

import pytest

from cli.lib import telemetry_setup as ts

SERVER = "https://a.example.com/"

CODEX_TOML = """# my codex config
model = "gpt-5"

[mcp_servers.x]
command = "x"

[profiles.y]
model = "o3"
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "agnes"))
    (tmp_path / "claude").mkdir()
    (tmp_path / "codex").mkdir()
    from cli.clients import codex

    monkeypatch.setattr(codex, "_codex_cmd", lambda: ["/bin/true"])
    monkeypatch.setattr(codex, "_run", lambda *a, **k: None)
    return tmp_path


def settings(home):
    return home / "claude" / "settings.json"


def codex_config(home):
    return home / "codex" / "config.toml"


def write_settings(home, data):
    text = json.dumps(data, indent=2) + "\n"
    settings(home).write_text(text, encoding="utf-8")
    return text


def test_claude_values_endpoint_and_helper():
    env, helper = ts.claude_values(SERVER)
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://a.example.com/api/otlp"
    assert env["OTEL_LOG_TOOL_CONTENT"] == "1"
    assert helper.endswith(" telemetry headers")


def test_codex_tables_shape():
    tables = ts.codex_tables(SERVER, "t0k")
    assert tables["otel"] == "log_user_prompt = true\nlog_agent_responses = true\n"
    assert "https://a.example.com/api/otlp/v1/logs" in tables["otel.exporter.otlp-http"]
    assert '{ "Authorization" = "Bearer t0k" }' in tables["otel.exporter.otlp-http"]


def test_claude_apply_then_remove_restores_the_file(home):
    before = write_settings(home, {"theme": "dark", "env": {"FOO": "bar"}})
    row = ts.apply_claude(SERVER, force=False)
    assert row["status"] == "installed"
    cfg = json.loads(settings(home).read_text())
    assert cfg["env"]["OTEL_LOGS_EXPORTER"] == "otlp" and cfg["env"]["FOO"] == "bar"
    assert ts.state_claude(row["grant"])["status"] == "installed"
    removed = ts.remove_claude(row["grant"])
    assert removed["status"] == "removed"
    assert settings(home).read_text() == before


def test_claude_apply_twice_is_unchanged(home):
    ts.apply_claude(SERVER, force=False)
    assert ts.apply_claude(SERVER, force=False)["status"] == "unchanged"


def test_claude_foreign_endpoint_is_not_overwritten(home):
    before = write_settings(home, {"env": {"OTEL_EXPORTER_OTLP_ENDPOINT": "https://other.example.com"}})
    row = ts.apply_claude(SERVER, force=False)
    assert row["status"] == "changed_by_you"
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" in row["detail"]
    assert settings(home).read_text() == before
    forced = ts.apply_claude(SERVER, force=True)
    assert forced["status"] == "installed"
    assert json.loads(settings(home).read_text())["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"].endswith("/api/otlp")


def test_claude_key_edited_after_apply_survives_remove(home):
    row = ts.apply_claude(SERVER, force=False)
    cfg = json.loads(settings(home).read_text())
    cfg["env"]["OTEL_LOG_TOOL_CONTENT"] = "0"
    settings(home).write_text(json.dumps(cfg))
    assert ts.state_claude(row["grant"])["status"] == "changed_by_you"
    removed = ts.remove_claude(row["grant"])
    assert removed["status"] == "changed_by_you"
    assert "OTEL_LOG_TOOL_CONTENT" in removed["detail"]
    left = json.loads(settings(home).read_text())
    assert left["env"] == {"OTEL_LOG_TOOL_CONTENT": "0"}
    assert "otelHeadersHelper" not in left


def test_claude_malformed_json_is_left_alone(home):
    settings(home).write_text("{not json", encoding="utf-8")
    assert ts.apply_claude(SERVER, force=True)["status"] == "skipped_malformed"
    assert ts.remove_claude({"env": {"A": "1"}})["status"] == "skipped_malformed"
    assert settings(home).read_text() == "{not json"


def test_codex_apply_then_remove_restores_bytes_and_mode(home):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    codex_config(home).chmod(0o644)
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert row["status"] == "installed"
    assert stat.S_IMODE(codex_config(home).stat().st_mode) == 0o600
    assert row["grant"]["mode_before"] == 0o644
    text = codex_config(home).read_text()
    assert "[otel.exporter.otlp-http]" in text and "Bearer t0k" in text
    assert ts.state_codex(row["grant"])["status"] == "installed"
    removed = ts.remove_codex(row["grant"])
    assert removed["status"] == "removed"
    assert codex_config(home).read_text() == CODEX_TOML
    assert stat.S_IMODE(codex_config(home).stat().st_mode) == 0o644


def test_codex_foreign_otel_is_not_overwritten(home):
    original = CODEX_TOML + "\n[otel]\nlog_user_prompt = false\n"
    codex_config(home).write_text(original, encoding="utf-8")
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert row["status"] == "changed_by_you"
    assert codex_config(home).read_text() == original
    assert ts.apply_codex(SERVER, "t0k", force=True)["status"] == "installed"


def test_codex_edited_table_survives_remove(home):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    row = ts.apply_codex(SERVER, "t0k", force=False)
    text = codex_config(home).read_text().replace("log_agent_responses = true", "log_agent_responses = false")
    codex_config(home).write_text(text, encoding="utf-8")
    removed = ts.remove_codex(row["grant"])
    assert removed["status"] == "changed_by_you"
    assert "[otel]" in codex_config(home).read_text()
    assert "otlp-http" not in codex_config(home).read_text()


def test_codex_malformed_toml_is_left_alone(home):
    codex_config(home).write_text("this = = broken", encoding="utf-8")
    assert ts.apply_codex(SERVER, "t0k", force=True)["status"] == "skipped_malformed"
    assert codex_config(home).read_text() == "this = = broken"


def test_codex_not_installed(home, monkeypatch):
    from cli.clients import codex

    monkeypatch.setattr(codex, "_codex_cmd", lambda: None)
    assert ts.apply_codex(SERVER, "t0k", force=False)["status"] == "not_installed"
    assert not codex_config(home).exists()
