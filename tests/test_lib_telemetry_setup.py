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


def test_claude_values_endpoint_and_helper(home):
    env, helper = ts.claude_values(SERVER)
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://a.example.com/api/otlp"
    assert env["OTEL_LOG_TOOL_CONTENT"] == "1"
    assert helper == str(home / "agnes" / "telemetry-headers.sh")


def test_claude_helper_lives_in_the_profile_config_dir(home, monkeypatch):
    monkeypatch.setenv("AGNES_PROFILE", "work")
    _, helper = ts.claude_values(SERVER)
    assert helper == str(home / "agnes" / "profiles" / "work" / "telemetry-headers.sh")


def test_codex_tables_shape():
    tables = ts.codex_tables(SERVER, "t0k")
    assert tables["otel"] == "log_user_prompt = true\nlog_agent_responses = true\n"
    assert "https://a.example.com/api/otlp/v1/logs" in tables["otel.exporter.otlp-http"]
    assert '{ "Authorization" = "Bearer t0k" }' in tables["otel.exporter.otlp-http"]


def test_claude_apply_then_remove_restores_the_file(home):
    from cli.lib import telemetry_token

    telemetry_token.save({"token": "t0k", "token_id": "t1", "server": SERVER})
    before = write_settings(home, {"theme": "dark", "env": {"FOO": "bar"}})
    row = ts.install_claude(SERVER, force=False)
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
    assert ts.state_codex(row["grant"], "t0k")["status"] == "installed"
    removed = ts.remove_codex(row["grant"], "t0k")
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
    removed = ts.remove_codex(row["grant"], "t0k")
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


def test_claude_rotation_with_previous_needs_no_force(home):
    first = ts.apply_claude(SERVER, force=False)
    second = ts.apply_claude("https://b.example.com", force=False, previous=first["grant"])
    assert second["status"] == "installed"
    assert (
        json.loads(settings(home).read_text())["env"]["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://b.example.com/api/otlp"
    )
    assert ts.apply_claude("https://c.example.com", force=False)["status"] == "changed_by_you"


def test_claude_unchanged_returns_the_previous_grant(home):
    first = ts.apply_claude(SERVER, force=False)
    again = ts.apply_claude(SERVER, force=False, previous=first["grant"])
    assert again["status"] == "unchanged"
    assert again["grant"] == first["grant"]


def test_claude_preexisting_identical_key_is_not_ours(home):
    before = write_settings(home, {"env": {"OTEL_METRICS_EXPORTER": "none", "FOO": "bar"}})
    row = ts.apply_claude(SERVER, force=False)
    assert "OTEL_METRICS_EXPORTER" not in row["grant"]["env"]
    ts.remove_claude(row["grant"])
    assert settings(home).read_text() == before


def test_claude_remove_keeps_preexisting_empty_env_and_file(home):
    before = write_settings(home, {"env": {}})
    row = ts.apply_claude(SERVER, force=False)
    ts.remove_claude(row["grant"])
    assert settings(home).read_text() == before


def test_claude_remove_deletes_a_file_it_created(home):
    row = ts.apply_claude(SERVER, force=False)
    assert row["grant"]["file_created"] is True
    ts.remove_claude(row["grant"])
    assert not settings(home).exists()


def test_claude_keeps_the_settings_file_mode(home):
    write_settings(home, {"theme": "dark"})
    settings(home).chmod(0o644)
    row = ts.apply_claude(SERVER, force=False)
    assert stat.S_IMODE(settings(home).stat().st_mode) == 0o644
    ts.remove_claude(row["grant"])
    assert stat.S_IMODE(settings(home).stat().st_mode) == 0o644


def test_claude_env_that_is_not_an_object_says_so(home):
    write_settings(home, {"env": "nope"})
    row = ts.apply_claude(SERVER, force=True)
    assert row["status"] == "skipped_malformed"
    assert "env" in row["detail"] and "JSON" not in row["detail"]


def test_codex_token_file_is_never_more_permissive_than_0600(home, monkeypatch):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    codex_config(home).chmod(0o644)
    real = ts._toml.replace_table
    modes = []

    def spy(path, header, body):
        modes.append(stat.S_IMODE(path.stat().st_mode))
        real(path, header, body)
        modes.append(stat.S_IMODE(path.stat().st_mode))
        if header == ts.OTEL_HEADER:
            raise RuntimeError("boom")

    monkeypatch.setattr(ts._toml, "replace_table", spy)
    with pytest.raises(RuntimeError):
        ts.apply_codex(SERVER, "t0k", force=False)
    assert modes and all(m == 0o600 for m in modes)
    assert stat.S_IMODE(codex_config(home).stat().st_mode) == 0o600


def test_codex_rotation_and_reapply_keep_the_original_mode(home):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    codex_config(home).chmod(0o644)
    first = ts.apply_codex(SERVER, "old", force=False)
    second = ts.apply_codex(SERVER, "new", force=False, previous=first["grant"], previous_token="old")
    assert second["status"] == "installed"
    assert second["grant"]["mode_before"] == 0o644
    assert "Bearer new" in codex_config(home).read_text()
    ts.remove_codex(second["grant"], "new")
    assert codex_config(home).read_text() == CODEX_TOML
    assert stat.S_IMODE(codex_config(home).stat().st_mode) == 0o644


def test_codex_unchanged_returns_the_previous_grant(home):
    first = ts.apply_codex(SERVER, "t0k", force=False)
    again = ts.apply_codex(SERVER, "t0k", force=False, previous=first["grant"])
    assert again["status"] == "unchanged"
    assert again["grant"] == first["grant"]


def test_codex_another_exporter_is_a_clash(home):
    original = CODEX_TOML + '\n[otel.exporter.otlp-grpc]\nendpoint = "https://o.example.com"\n'
    codex_config(home).write_text(original, encoding="utf-8")
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert row["status"] == "changed_by_you"
    assert "otlp-grpc" in row["detail"]
    assert codex_config(home).read_text() == original


def test_state_codex(home):
    assert ts.state_codex(None)["status"] == "absent"
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert ts.state_codex(row["grant"], "t0k")["status"] == "installed"
    text = codex_config(home).read_text().replace("Bearer t0k", "Bearer zzz")
    codex_config(home).write_text(text, encoding="utf-8")
    assert ts.state_codex(row["grant"], "t0k")["status"] == "changed_by_you"
    ts.remove_codex(row["grant"], "t0k")
    assert ts.state_codex(row["grant"], "t0k")["status"] == "changed_by_you"


def test_state_reports_absent_before_enable_and_missing_after_the_settings_are_gone(home):
    assert ts.state_claude(None)["status"] == "absent"
    claude = ts.apply_claude(SERVER, force=False)
    codex = ts.apply_codex(SERVER, "t0k", force=False)
    settings(home).write_text("{}", encoding="utf-8")
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    assert ts.state_claude(claude["grant"])["status"] == "missing"
    assert ts.state_codex(codex["grant"])["status"] == "missing"


def test_codex_grant_holds_a_placeholder_never_the_token(home):
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert "t0k" not in json.dumps(row["grant"])
    assert ts.TOKEN_PLACEHOLDER in json.dumps(row["grant"])
    assert ts.state_codex(row["grant"], "t0k")["status"] == "installed"
    assert ts.state_codex(row["grant"], "other")["status"] == "changed_by_you"
    assert ts.state_codex(row["grant"])["status"] == "changed_by_you"


def test_codex_remove_with_the_token_restores_the_file(home):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert ts.remove_codex(row["grant"], "t0k")["status"] == "removed"
    assert codex_config(home).read_text() == CODEX_TOML


def test_codex_rotation_with_the_previous_token_needs_no_force(home):
    first = ts.apply_codex(SERVER, "old", force=False)
    second = ts.apply_codex(SERVER, "new", force=False, previous=first["grant"], previous_token="old")
    assert second["status"] == "installed"
    assert "Bearer new" in codex_config(home).read_text()


def test_codex_remove_keeps_0600_while_an_edited_exporter_stays(home):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    codex_config(home).chmod(0o644)
    row = ts.apply_codex(SERVER, "t0k", force=False)
    text = codex_config(home).read_text().replace("/api/otlp/v1/logs", "/api/otlp/v1/edited")
    codex_config(home).write_text(text, encoding="utf-8")
    removed = ts.remove_codex(row["grant"], "t0k")
    assert removed["status"] == "changed_by_you"
    assert "0600" in removed["detail"]
    assert stat.S_IMODE(codex_config(home).stat().st_mode) == 0o600


def test_codex_remove_without_a_known_token_keeps_the_exporter_and_the_mode(home):
    codex_config(home).write_text(CODEX_TOML, encoding="utf-8")
    codex_config(home).chmod(0o644)
    row = ts.apply_codex(SERVER, "t0k", force=False)
    removed = ts.remove_codex(row["grant"])
    assert removed["status"] == "changed_by_you"
    assert removed["detail"] == "cannot confirm the token; remove [otel.exporter.otlp-http] by hand"
    text = codex_config(home).read_text()
    assert "[otel.exporter.otlp-http]" in text and "Bearer t0k" in text
    assert "log_user_prompt" not in text
    assert stat.S_IMODE(codex_config(home).stat().st_mode) == 0o600


def test_an_unknown_token_never_proves_ownership(home):
    row = ts.apply_codex(SERVER, "t0k", force=False)
    assert ts.state_codex(row["grant"])["status"] == "changed_by_you"
    rotated = ts.apply_codex(SERVER, "new", force=False, previous=row["grant"], previous_token=None)
    assert rotated["status"] == "changed_by_you"
    assert "Bearer t0k" in codex_config(home).read_text()


def test_claude_helper_is_quoted_for_the_windows_shell(monkeypatch):
    import sys

    monkeypatch.setattr(sys, "platform", "win32")
    plain = r"C:\Users\u\.config\agnes\telemetry-headers.cmd"
    assert ts._helper_command(plain) == plain
    spaced = r"C:\Users\Jane Doe\.config\agnes\telemetry-headers.cmd"
    assert ts._helper_command(spaced) == f'"{spaced}"'
    assert ts._helper_command(r"C:\Users\R&D\x.cmd") == r'"C:\Users\R&D\x.cmd"'


def test_the_windows_helper_reads_the_file_next_to_it(home, monkeypatch):
    import sys

    from cli.lib import telemetry_token

    monkeypatch.setattr(sys, "platform", "win32")
    body = telemetry_token.helper_body().decode("ascii")
    assert telemetry_token.helper_path().name == "telemetry-headers.cmd"
    assert body.count("\r\n") == body.count("\n")
    assert 'type "%~dp0telemetry-headers.json"' in body
    assert f">&2 echo {telemetry_token.HELPER_REFUSAL}\r\nexit /b 1" in body
    assert str(home) not in body


def test_the_header_is_published_only_for_this_servers_otlp_url(home):
    from cli.lib import telemetry_token

    idn, spaced = "https://m\u00fcnich.example", "https://a.example.com/team%20one"
    cases = [
        (SERVER, "https://A.EXAMPLE.COM:443/api/otlp/v1/logs", True),
        (idn, f"{idn}/api/otlp/v1/logs", True),
        ("https://fa\u00df.de", "https://fass.de/api/otlp/v1/logs", False),
        (spaced, f"{spaced}/api/otlp/v1/logs", True),
        (spaced, f"{spaced}/api/otlp/%2e%2e/v1/logs", False),
        (SERVER, "https://a.example.com/api/otlp/v1/../v1/logs", False),
        (SERVER, "https://a.example.com/api/otlp//evil.example/v1/logs", False),
        (SERVER, "https://a.example.com/api/otlp/\\@evil.example/v1/logs", False),
        (SERVER, "https://a.example.com@evil.example/api/otlp/v1/logs", False),
        (SERVER, "https://a.example.com.evil.example/api/otlp/v1/logs", False),
        (SERVER, "https://\u0430.example.com/api/otlp/v1/logs", False),
        (SERVER, "https://a.example.com:8443/api/otlp/v1/logs", False),
        (SERVER, "http://a.example.com/api/otlp/v1/logs", False),
        (SERVER, "https://a.example.com/api/otlpx/v1/logs", False),
        (SERVER, "https://a.example.com:99999/api/otlp/v1/logs", False),
    ]
    for server, value, accepted in cases:
        telemetry_token.save({"token": "t0k", "token_id": "t1", "server": server})
        endpoint = ts.claude_values(server)[0]["OTEL_EXPORTER_OTLP_ENDPOINT"]
        write_settings(
            home, {"env": {"OTEL_EXPORTER_OTLP_ENDPOINT": endpoint, "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": value}}
        )
        withheld = ts.publish_claude_header(server)
        assert telemetry_token.headers_path().exists() is accepted, value
        assert ("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT" in withheld) is not accepted, value
