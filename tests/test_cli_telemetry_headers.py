import json

import pytest

from cli.main import app
from tests._cli import CliRunner

RECORD = {
    "token": "t0k",
    "token_id": "1",
    "name": "telemetry laptop",
    "server": "https://a.example.com",
    "minted_at": "2026-10-04T00:00:00Z",
}


def sign_in(tmp_path):
    (tmp_path / "token.json").write_text(json.dumps({"access_token": "pat", "email": "t@example.com"}))


def test_headers_prints_the_stored_token(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    sign_in(tmp_path)
    monkeypatch.setenv("AGNES_SERVER", "https://a.example.com")
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"Authorization": "Bearer t0k"}
    assert oct((tmp_path / "telemetry.json").stat().st_mode & 0o777) == "0o600"


def test_headers_without_a_token_prints_an_empty_object(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 1
    assert r.stdout.strip() == "{}"
    assert "agnes telemetry enable" in r.stderr


def test_headers_for_another_server_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    sign_in(tmp_path)
    monkeypatch.setenv("AGNES_SERVER", "https://b.example.com")
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 1
    assert r.stdout.strip() == "{}"
    assert "https://a.example.com" in r.stderr


def test_headers_without_a_server_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    sign_in(tmp_path)
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 1
    assert r.stdout.strip() == "{}"
    assert "No Agnes server" in r.stderr
    assert "t0k" not in r.stderr


def test_headers_answers_when_the_cli_login_is_signed_out(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SERVER", "https://a.example.com")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 0
    assert json.loads(r.stdout) == {"Authorization": "Bearer t0k"}


def test_headers_signed_out_still_refuses_another_server(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SERVER", "https://b.example.com")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 1
    assert r.stdout.strip() == "{}"
    assert "t0k" not in r.stderr


def test_clear_removes_the_record(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    telemetry_token.clear()
    assert telemetry_token.load() is None


def test_headers_refuse_after_an_explicit_logout(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SERVER", "https://a.example.com")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    sign_in(tmp_path)
    deleted = []

    def fake_delete(path, **kw):
        deleted.append((path, kw["headers"]))
        return type("R", (), {"status_code": 204})()

    monkeypatch.setattr("cli.client.api_delete", fake_delete)
    assert CliRunner().invoke(app, ["auth", "logout"]).exit_code == 0
    assert ("/auth/tokens/1", {"Authorization": "Bearer pat"}) in deleted
    assert telemetry_token.load() is None
    r = CliRunner().invoke(app, ["telemetry", "headers"])
    assert r.exit_code == 1
    assert r.stdout.strip() == "{}"
    assert "No telemetry token stored. Run: agnes telemetry enable" in r.stderr


def test_logout_without_a_cli_login_still_clears_the_local_telemetry_record(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SERVER", "https://a.example.com")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    from cli.lib import telemetry_token

    telemetry_token.save(RECORD)
    monkeypatch.setattr("cli.client.api_delete", lambda *a, **k: pytest.fail("no login to authorise a revoke"))
    CliRunner().invoke(app, ["auth", "logout"])
    assert telemetry_token.load() is None
