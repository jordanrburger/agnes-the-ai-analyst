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


@pytest.fixture
def logout_env(tmp_path, monkeypatch):
    import httpx

    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SERVER", "https://a.example.com")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    state = {"status": 204, "requests": []}

    def handler(request):
        state["requests"].append(request)
        return httpx.Response(state["status"])

    def fake_client(timeout=30.0):
        return httpx.Client(base_url="https://a.example.com", transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr("cli.client.get_client", fake_client)
    return state


@pytest.mark.parametrize(
    "login,record_server,status,kept,state_name",
    [
        (True, "https://a.example.com", 204, False, "revoked"),
        (True, "https://a.example.com", 404, False, "revoked"),
        (True, "https://a.example.com", 500, True, "kept_unrevoked"),
        (False, "https://a.example.com", 204, True, "kept_unrevoked"),
        (True, "https://other.example.com", 204, True, "kept_other_server"),
    ],
)
def test_logout_keeps_the_telemetry_record_unless_the_revoke_is_confirmed(
    tmp_path, logout_env, login, record_server, status, kept, state_name
):
    from cli.lib import telemetry_token

    telemetry_token.save({**RECORD, "server": record_server})
    if login:
        sign_in(tmp_path)
    logout_env["status"] = status
    r = CliRunner().invoke(app, ["auth", "logout", "--json"])
    assert r.exit_code == 0
    assert json.loads(r.stdout)["telemetry_token"] == state_name
    assert (telemetry_token.load() is not None) is kept
    telemetry_revokes = [q for q in logout_env["requests"] if q.url.path == "/auth/tokens/1"]
    assert bool(telemetry_revokes) is (login and record_server == "https://a.example.com")
    if state_name == "kept_other_server":
        assert "https://other.example.com" in r.stderr


def test_logout_revokes_the_telemetry_token_before_the_login_token(tmp_path, monkeypatch):
    import http.server
    import threading

    import jwt as pyjwt

    from cli.lib import telemetry_token

    deleted = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_DELETE(self):
            deleted.append(self.path)
            rejected = self.path == "/auth/tokens/1" and "/auth/tokens/login-1" in deleted
            self.send_response(401 if rejected else 204)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    server = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("AGNES_SERVER", server)
        monkeypatch.delenv("AGNES_TOKEN", raising=False)
        login = pyjwt.encode({"jti": "login-1", "email": "t@example.com"}, "k" * 32, algorithm="HS256")
        (tmp_path / "token.json").write_text(json.dumps({"access_token": login, "email": "t@example.com"}))
        telemetry_token.save({**RECORD, "server": server})
        r = CliRunner().invoke(app, ["auth", "logout", "--json"])
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert r.exit_code == 0
    body = json.loads(r.stdout)
    assert deleted == ["/auth/tokens/1", "/auth/tokens/login-1"]
    assert body["telemetry_token"] == "revoked"
    assert body["server_token_revoked"] is True
    assert telemetry_token.load() is None
    assert not (tmp_path / "token.json").exists()
