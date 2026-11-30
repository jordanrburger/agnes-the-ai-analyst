from __future__ import annotations

import io

import httpx
import pytest

from cli import profile
from cli.main import main

UNREACHABLE = "http://127.0.0.1:1"


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    profile.set_explicit_profile(None)
    monkeypatch.chdir(work)
    yield {"home": home, "cfg": cfg, "work": work}
    profile.set_explicit_profile(None)


def _run(monkeypatch, capsys, *argv: str) -> tuple[object, str]:
    monkeypatch.setattr("sys.argv", ["agnes", *argv])
    with pytest.raises(SystemExit) as info:
        main()
    code = info.value.code
    return (0 if code is None else code), capsys.readouterr().err


def _fake_get(monkeypatch: pytest.MonkeyPatch, behaviour) -> list[str]:
    seen: list[str] = []

    def fake(url, **kwargs):
        seen.append(url)
        return behaviour(url, kwargs)

    monkeypatch.setattr(httpx, "get", fake)
    return seen


def test_chat_sessions_unreachable_explicit_server(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", UNREACHABLE)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "Can't reach the agnes server for GET /api/chat/sessions" in err
    assert "internal CLI error" not in err
    assert "not configured" not in err
    assert "last-error.log" in err


def test_saved_server_unreachable_keeps_connection_message(iso, monkeypatch, capsys):
    (iso["cfg"] / "config.yaml").write_text(f"server: {UNREACHABLE}\n", encoding="utf-8")
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "Can't reach the agnes server" in err
    assert "not configured" not in err


def test_unconfigured_profile_names_missing_server(iso, monkeypatch, capsys):
    def refuse(url, kwargs):
        raise httpx.ConnectError("refused", request=httpx.Request("GET", url))

    seen = _fake_get(monkeypatch, refuse)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert seen == ["http://localhost:8000/api/chat/sessions"]
    assert code == 1
    assert "No agnes server is configured for this profile" in err
    assert "agnes init --server-url <URL> --token-file <path>" in err
    assert "agnes auth login --server <URL>" in err
    assert "--token <PAT>" not in err
    assert "VPN" not in err
    assert "internal CLI error" not in err
    assert "last-error.log" in err


def test_explicit_localhost_keeps_connection_message(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "http://localhost:8000")

    def refuse(url, kwargs):
        raise httpx.ConnectError("refused", request=httpx.Request("GET", url))

    _fake_get(monkeypatch, refuse)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "Can't reach the agnes server" in err
    assert "not configured" not in err


def test_working_implicit_localhost_still_answers(iso, monkeypatch, capsys):
    seen = _fake_get(
        monkeypatch,
        lambda url, kwargs: httpx.Response(200, json={"sessions": [], "next_cursor": None}),
    )
    code, err = _run(monkeypatch, capsys, "chat", "sessions", "--json")
    assert code == 0
    assert seen == ["http://localhost:8000/api/chat/sessions"]
    assert "Error" not in err


def test_read_timeout_reports_the_real_timeout(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")

    def slow(url, kwargs):
        request = httpx.Client(timeout=kwargs["timeout"]).build_request("GET", url)
        raise httpx.ReadTimeout("timed out", request=request)

    _fake_get(monkeypatch, slow)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "read timeout (30s) for GET /api/chat/sessions" in err
    assert "300" not in err
    assert "internal CLI error" not in err


def test_read_timeout_without_known_duration_is_duration_neutral(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")

    def slow(url, kwargs):
        raise httpx.ReadTimeout("timed out")

    _fake_get(monkeypatch, slow)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "Server didn't respond within the read timeout for request." in err
    assert "300" not in err
    assert "internal CLI error" not in err


def test_http_status_error_is_not_reported_as_unreachable(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")
    _fake_get(monkeypatch, lambda url, kwargs: httpx.Response(500, json={"detail": "boom"}))
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "boom" in err
    assert "Can't reach" not in err
    assert "internal CLI error" not in err


def test_post_command_unreachable(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", UNREACHABLE)
    code, err = _run(monkeypatch, capsys, "library", "add", "skill", "x")
    assert code == 1
    assert "Can't reach the agnes server for POST /api/library/skill/x/membership" in err
    assert "internal CLI error" not in err


def test_raw_client_command_keeps_its_own_message(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", UNREACHABLE)
    code, err = _run(monkeypatch, capsys, "admin", "telemetry", "summary")
    assert code == 1
    assert "[err] cannot reach server" in err


def test_empty_config_dir_writes_nothing_into_cwd(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_CONFIG_DIR", "")
    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK")
    monkeypatch.setenv("AGNES_SERVER", UNREACHABLE)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert list(iso["work"].iterdir()) == []
    assert (iso["home"] / ".config" / "agnes" / "last-error.log").is_file()


def test_api_helpers_name_the_missing_server(iso, monkeypatch):
    from cli.client import AgnesTransportError, api_get

    def refuse(self, request, **kwargs):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(httpx.Client, "send", refuse)
    with pytest.raises(AgnesTransportError) as info:
        api_get("/api/documentation/agent-wallet")
    assert info.value.user_message == "No agnes server is configured for this profile."
    assert "agnes init --server-url <URL> --token-file <path>" in info.value.hint
    assert "--token <PAT>" not in info.value.hint


def test_api_helpers_keep_the_connection_message_for_a_configured_server(iso, monkeypatch):
    from cli.client import AgnesTransportError, api_get

    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")

    def refuse(self, request, **kwargs):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(httpx.Client, "send", refuse)
    with pytest.raises(AgnesTransportError) as info:
        api_get("/api/documentation/agent-wallet")
    assert info.value.user_message == "Can't reach the agnes server for GET /api/documentation/agent-wallet."
    assert "VPN" in info.value.hint


def test_non_agnes_host_failure_is_not_reported_as_an_agnes_outage(iso, monkeypatch, capsys):
    import cli.commands.chat as chat_mod

    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")

    def refuse(path, **kwargs):
        url = "https://storage.example.net/v2/storage/tables"
        raise httpx.ConnectError("refused", request=httpx.Request("GET", url))

    monkeypatch.setattr(chat_mod, "api_get_json", refuse)
    code, err = _run(monkeypatch, capsys, "chat", "sessions")
    assert code == 1
    assert "Can't reach storage.example.net for GET /v2/storage/tables." in err
    assert "agnes server" not in err
    assert "agnes status" not in err
    assert "last-error.log" in err


def test_input_that_is_not_utf8_is_named_not_an_internal_error(iso, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b'{"sql": "caf\xe9"}'), encoding="utf-8"))
    code, err = _run(monkeypatch, capsys, "query", "--stdin")
    assert code == 1
    assert "Error: text that is not UTF-8 (byte 0xe9); if you passed a file or piped input, save it as UTF-8" in err
    assert "internal CLI error" not in err


def test_query_argument_with_non_utf8_bytes_is_rejected_before_send(iso, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(500)

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    sql = b"SELECT \xff\xfe".decode("utf-8", errors="surrogateescape")
    code, err = _run(monkeypatch, capsys, "query", sql)
    assert seen == []
    assert code == 1
    assert "not UTF-8 (byte 0xff)" in err
    assert "UTF-8 and try again" in err
    assert "internal CLI error" not in err
