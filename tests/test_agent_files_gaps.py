from __future__ import annotations

import asyncio
import base64
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from tests._cli import CliRunner
from tests.test_agent_session_files import (
    LARGE_BYTES,
    OWNER_EMAIL,
    PUBLIC_ORIGIN,
    SMALL_BYTES,
    SYNC_SESSION,
    FakeChatRepo,
    _agent_pat,
    _ask_sync,
    _auth,
    _install_producing_turn,
    _mint,
    _run_cli,
    _seed_harvested,
    _stream_bridge,
)
from tests.test_agent_session_files import env as _env_fixture

env = _env_fixture
runner = CliRunner()


def _inflight_continue_job(env, session_id: str) -> str:
    from src.repositories import jobs_repo

    job = jobs_repo().enqueue(
        "agent_response",
        {
            "mode": "continue",
            "owner_user_id": "owner1",
            "owner_email": OWNER_EMAIL,
            "agent_id": env["agent_id"],
            "chat_id": session_id,
            "metadata": {},
            "response_format": None,
        },
    )
    return job["id"]


def _write_large_output(session_id: str, name: str = "deck.pptx", data: bytes = LARGE_BYTES) -> None:
    from app.chat.workdir import session_dir_for

    out = session_dir_for(OWNER_EMAIL, session_id) / "outputs"
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_bytes(data)


def _shared_token(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def test_g1_in_flight_job_exposes_its_session_id(env):
    env["repo"].add(SYNC_SESSION, user_email=OWNER_EMAIL, agent_id=env["agent_id"])
    continue_job = _inflight_continue_job(env, SYNC_SESSION)
    queued = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "x", "background": True},
        headers=_auth(env["owner_token"]),
    )
    fresh_job = queued.json()["job_id"]

    running = env["client"].get(f"/api/v1/jobs/{continue_job}", headers=_auth(env["owner_token"])).json()
    assert running["session_id"] == SYNC_SESSION
    assert not running["result"] and not running["error"]

    not_started = env["client"].get(f"/api/v1/jobs/{fresh_job}", headers=_auth(env["owner_token"])).json()
    assert not_started["session_id"] is None


def test_g1_in_flight_job_over_cap_file_gets_a_link_over_mcp_and_cli(env):
    env["repo"].add(SYNC_SESSION, user_email=OWNER_EMAIL, agent_id=env["agent_id"])
    _write_large_output(SYNC_SESSION)
    job_id = _inflight_continue_job(env, SYNC_SESSION)

    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="outputs/deck.pptx"
    )
    assert body["inline"] is False
    assert body["download_url"].startswith(f"{PUBLIC_ORIGIN}/api/v1/files/shared/")
    assert body["size_bytes"] == len(LARGE_BYTES)

    listed = _run_cli(env, ["agent", "files", job_id, "--job", "--json"])
    assert listed.exit_code == 0, listed.output
    assert {f["path"] for f in json.loads(listed.stdout)} == {"outputs/deck.pptx"}
    link = _run_cli(env, ["agent", "file", job_id, "outputs/deck.pptx", "--job", "--link", "--json"])
    assert link.exit_code == 0, link.output
    fetched = TestClient(env["app"]).get(json.loads(link.stdout)["url"].removeprefix(PUBLIC_ORIGIN))
    assert fetched.content == LARGE_BYTES


def test_g1_job_without_a_session_yet_is_a_typed_retry_not_an_exception(env):
    from app.api.mcp import foundation_tools as ft

    queued = env["client"].post(
        "/api/v1/agents/support-bot/responses",
        json={"input": "x", "background": True},
        headers=_auth(env["owner_token"]),
    )
    job_id = queued.json()["job_id"]

    async def over_cap(download_path, path, headers):
        return None, 999_999

    env["monkeypatch"].setattr(ft, "_fetch_inline_or_size", over_cap)
    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="outputs/deck.pptx"
    )
    assert body["error"] == "session_not_started"
    assert body["retryable"] is True
    assert body["download_url"] is None

    cli = _run_cli(env, ["agent", "files", job_id, "--job"])
    assert cli.exit_code == 1
    assert "not started its session yet" in cli.stderr
    assert "Retry" in cli.stderr


class _Resp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _ask_cli(args: list[str], *, post, get):
    from cli.main import app as cli_app

    with (
        patch("cli.commands.agent.api_post", post),
        patch("cli.commands.agent.api_get", get),
        patch("cli.commands.agent._resolve_runtime_ref", lambda s: s),
    ):
        return runner.invoke(cli_app, args)


def test_g2_ask_text_mode_keeps_stdout_the_answer_and_puts_the_handle_on_stderr():
    listing = {
        "files": [
            {"path": "outputs/deck.pptx", "name": "deck.pptx", "size_bytes": 2048},
            {"path": "outputs/c.csv", "name": "c.csv", "size_bytes": 5, "session_id": "child-1"},
        ]
    }
    res = _ask_cli(
        ["agent", "ask", "support-bot", "make deck"],
        post=lambda *a, **k: _Resp(200, {"answer": "Done", "session_id": "sess-abc123"}),
        get=lambda path, **k: _Resp(200, listing),
    )
    assert res.exit_code == 0, res.output
    assert res.stdout == "Done\n"
    assert "session: sess-abc123" in res.stderr
    assert "outputs/deck.pptx" in res.stderr
    assert "(session child-1)" in res.stderr
    assert "agnes agent file sess-abc123 <path>" in res.stderr
    assert "sess-abc123" not in res.stdout


def test_g2_ask_text_mode_without_files_still_prints_the_session_id():
    res = _ask_cli(
        ["agent", "ask", "support-bot", "hi"],
        post=lambda *a, **k: _Resp(200, {"answer": "Hello", "session_id": "sess-q"}),
        get=lambda path, **k: _Resp(200, {"files": []}),
    )
    assert res.stdout == "Hello\n"
    assert "session: sess-q" in res.stderr
    assert "files (" not in res.stderr


def test_g2_ask_json_mode_merges_files_into_stdout_json():
    listing = {"files": [{"path": "outputs/a.csv", "name": "a.csv", "size_bytes": 3}]}
    res = _ask_cli(
        ["agent", "ask", "support-bot", "hi", "--json"],
        post=lambda *a, **k: _Resp(200, {"answer": "Hello", "session_id": "sess-j"}),
        get=lambda path, **k: _Resp(200, listing),
    )
    payload = json.loads(res.stdout)
    assert payload["session_id"] == "sess-j"
    assert payload["files"][0]["path"] == "outputs/a.csv"
    assert "session:" not in res.stderr


def test_g2_background_job_result_lists_the_session_files_on_stderr():
    from cli.main import app as cli_app

    job = {"status": "completed", "result": {"answer": "ok", "session_id": "sess-bg"}, "session_id": "sess-bg"}
    listing = {"files": [{"path": "outputs/r.csv", "name": "r.csv", "size_bytes": 9}]}
    with patch("cli.commands.agent.api_get", lambda path, **k: _Resp(200, job if "/jobs/" in path else listing)):
        res = runner.invoke(cli_app, ["agent", "job", "j1"])
    assert res.exit_code == 0, res.output
    assert res.stdout == "ok\n"
    assert "session: sess-bg" in res.stderr
    assert "outputs/r.csv" in res.stderr


def test_g2_failed_ask_prints_session_and_raw_answer_on_stderr():
    body = {
        "code": "schema_validation_failed",
        "message": "bad",
        "session_id": "sess-422",
        "raw_answer": "the paid answer",
    }
    res = _ask_cli(
        ["agent", "ask", "support-bot", "hi"],
        post=lambda *a, **k: _Resp(422, body),
        get=lambda path, **k: _Resp(200, {"files": []}),
    )
    assert res.exit_code == 1
    assert "session: sess-422" in res.stderr
    assert "the paid answer" in res.stderr
    assert res.stdout == ""


def test_g2_chat_once_prints_the_session_handle_on_stderr_before_it_closes():
    from cli.commands import chat as chat_cmd

    calls = []
    listing = {"files": [{"path": "outputs/a.csv", "name": "a.csv", "size_bytes": 3}]}
    with (
        patch.object(chat_cmd, "api_get", lambda path, **k: _Resp(200, listing)),
        patch.object(chat_cmd, "_best_effort_delete_session", lambda sid: calls.append(sid)),
    ):
        chat_cmd._close_owned_session("sess-chat")
    assert calls == ["sess-chat"]


def test_g2_chat_once_json_mode_does_not_announce(capsys):
    from cli.commands import chat as chat_cmd

    with (
        patch.object(chat_cmd, "api_get", lambda path, **k: pytest.fail("no listing in --json mode")),
        patch.object(chat_cmd, "_best_effort_delete_session", lambda sid: None),
    ):
        chat_cmd._close_owned_session("sess-chat", announce=False)
    assert capsys.readouterr().err == ""


def test_g2_chat_close_announces_on_stderr(capsys):
    from cli.commands import chat as chat_cmd

    listing = {"files": [{"path": "outputs/a.csv", "name": "a.csv", "size_bytes": 3}]}
    with (
        patch.object(chat_cmd, "api_get", lambda path, **k: _Resp(200, listing)),
        patch.object(chat_cmd, "_best_effort_delete_session", lambda sid: None),
    ):
        chat_cmd._close_owned_session("sess-chat")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "session: sess-chat" in captured.err
    assert "outputs/a.csv" in captured.err


def _failing_validation(env):
    from app.api import agent_runtime

    async def bad(answer, fmt):
        return (False, None, "x" * 900)

    env["monkeypatch"].setattr(agent_runtime, "validate_async", bad)


class _Wrap(httpx.AsyncBaseTransport):
    def __init__(self, inner, rewrite=None, seen=None):
        self.inner = inner
        self.rewrite = rewrite
        self.seen = seen

    async def handle_async_request(self, request):
        if self.seen is not None:
            self.seen.append(request)
        if self.rewrite is not None:
            request = self.rewrite(request)
        return await self.inner.handle_async_request(request)


def _wrap_asgi(env, *, rewrite=None, seen=None):
    real = httpx._client.AsyncClient

    def factory(*args, **kwargs):
        return real(transport=_Wrap(httpx.ASGITransport(app=env["app"]), rewrite, seen), base_url="http://t")

    env["monkeypatch"].setattr(httpx, "AsyncClient", factory)


def _with_schema(request: httpx.Request) -> httpx.Request:
    if request.url.path.endswith("/responses"):
        body = json.loads(request.content)
        body["response_format"] = {"type": "object"}
        headers = {k: v for k, v in request.headers.items() if k.lower() != "content-length"}
        return httpx.Request(request.method, request.url, headers=headers, json=body)
    return request


def _ask_with_format(env) -> dict:
    _wrap_asgi(env, rewrite=_with_schema)
    return env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="deck")


def test_g3_mcp_agent_ask_422_returns_session_files_and_raw_answer(env):
    from app.api.mcp.foundation_tools import _MCP_RAW_ANSWER_MAX_CHARS

    _install_producing_turn(env, answer="paid answer " * 3000)
    _failing_validation(env)
    result = _ask_with_format(env)
    assert result["error"] == "schema_validation_failed"
    assert result["status_code"] == 422
    assert result["retryable"] is False
    assert result["session_id"] == SYNC_SESSION
    assert {f["path"] for f in result["files"]} == {"outputs/deck.pptx", "outputs/notes.csv"}
    assert "agent_session_file_download" in result["files_hint"]
    assert result["raw_answer_truncated"] is True
    assert len(result["raw_answer"]) == _MCP_RAW_ANSWER_MAX_CHARS
    assert len(result["message"]) <= 2000


def test_g3_mcp_agent_ask_503_evaluator_unavailable_is_retryable_and_keeps_the_handle(env):
    from app.api import agent_runtime
    from app.chat.structured_output import EvaluatorUnavailable

    _install_producing_turn(env)

    async def broken(answer, fmt):
        raise EvaluatorUnavailable("evaluator down")

    env["monkeypatch"].setattr(agent_runtime, "validate_async", broken)
    result = _ask_with_format(env)
    assert result["error"] == "evaluator_unavailable"
    assert result["status_code"] == 503
    assert result["retryable"] is True
    assert result["session_id"] == SYNC_SESSION
    assert result["raw_answer"] == "Done, files attached."
    assert result["raw_answer_truncated"] is False
    assert result["files"]


def test_g3_mcp_agent_ask_502_turn_failure_keeps_the_session_handle(env):
    from app.api import agent_runtime

    async def failing_turn(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        env["repo"].add("failed-session", user_email=user_email, agent_id=agent_id)
        return {
            "chat_id": "failed-session",
            "answer": "",
            "timed_out": False,
            "error": {"kind": "engine_refused", "message": "refused"},
        }

    env["monkeypatch"].setattr(agent_runtime, "run_one_shot", failing_turn)
    env["monkeypatch"].setattr(agent_runtime, "get_current_chat_manager", lambda: object())
    result = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    assert result["error"] == "engine_refused"
    assert result["status_code"] == 502
    assert result["session_id"] == "failed-session"
    assert "raw_answer" not in result


def test_g3_mcp_agent_ask_errors_without_a_session_still_raise(env):
    with pytest.raises(httpx.HTTPStatusError) as raised:
        env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="no-such-agent", prompt="x")
    assert raised.value.response.status_code == 404


def test_g4_mcp_download_without_content_length_stops_reading_at_the_cap(env):
    from app.api.mcp import foundation_tools as ft

    consumed = {"chunks": 0}
    chunk = b"x" * (64 * 1024)

    async def body():
        for _ in range(1600):
            consumed["chunks"] += 1
            yield chunk

    def handler(request):
        return httpx.Response(200, content=body())

    real = httpx._client.AsyncClient
    env["monkeypatch"].setattr(httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(handler)))
    data, size = asyncio.run(ft._fetch_inline_or_size("http://t/x", "p", {}))
    assert data is None
    assert size is None
    consumed_bytes = consumed["chunks"] * len(chunk)
    assert consumed_bytes < 4 * ft._MCP_INLINE_MAX_BYTES
    assert consumed_bytes < 100 * 1024 * 1024 / 20


def test_g4_mcp_download_without_content_length_still_inlines_a_small_file(env):
    from app.api.mcp import foundation_tools as ft

    async def body():
        yield b"abc"
        yield b"def"

    def handler(request):
        return httpx.Response(200, content=body())

    real = httpx._client.AsyncClient
    env["monkeypatch"].setattr(httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(handler)))
    data, size = asyncio.run(ft._fetch_inline_or_size("http://t/x", "p", {}))
    assert data == b"abcdef"
    assert size == 6


def test_g4_declared_oversize_length_is_not_read_at_all(env):
    from app.api.mcp import foundation_tools as ft

    consumed = {"chunks": 0}

    async def body():
        consumed["chunks"] += 1
        yield b"x" * 10

    def handler(request):
        return httpx.Response(200, content=body(), headers={"content-length": str(ft._MCP_INLINE_MAX_BYTES + 1)})

    real = httpx._client.AsyncClient
    env["monkeypatch"].setattr(httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(handler)))
    data, size = asyncio.run(ft._fetch_inline_or_size("http://t/x", "p", {}))
    assert data is None
    assert size == ft._MCP_INLINE_MAX_BYTES + 1


def test_g4_mcp_over_cap_without_length_reports_the_listed_size(env):
    from app.api.mcp import foundation_tools as ft

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]

    async def no_length(download_path, path, headers):
        return None, None

    env["monkeypatch"].setattr(ft, "_fetch_inline_or_size", no_length)
    body = env["call_tool"](
        "agent_session_file_download", as_token=env["owner_token"], session_id=session_id, path="outputs/deck.pptx"
    )
    assert body["size_bytes"] == len(LARGE_BYTES)
    assert body["download_url"].startswith(PUBLIC_ORIGIN)


def test_g4_cli_file_download_streams_to_disk_instead_of_buffering(env, tmp_path):
    from cli.main import app as cli_app

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    seen = {"stream": 0}
    bridge = _stream_bridge(env, env["owner_token"])

    def counting_stream(path, dest, /, **kwargs):
        seen["stream"] += 1
        return bridge(path, dest, **kwargs)

    def get_without_download(path, **kwargs):
        assert not path.endswith("/files/download"), "download must stream, not buffer"
        return env["client"].get(path, headers=_auth(env["owner_token"]), params=kwargs.get("params"))

    out = tmp_path / "deck.pptx"
    with (
        patch("cli.commands.agent.api_get", get_without_download),
        patch("cli.commands.agent.api_get_stream", counting_stream),
    ):
        res = runner.invoke(cli_app, ["agent", "file", session_id, "outputs/deck.pptx", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert seen["stream"] == 1
    assert out.read_bytes() == LARGE_BYTES
    assert f"Saved {len(LARGE_BYTES)} bytes" in res.stdout


def test_cli_file_refuses_to_overwrite_an_existing_file_without_force(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    out = tmp_path / "notes.csv"
    out.write_bytes(b"precious")
    res = _run_cli(env, ["agent", "file", session_id, "outputs/notes.csv", "--out", str(out)])
    assert res.exit_code == 1
    assert out.read_bytes() == b"precious"
    assert str(out) in res.stderr
    assert "--force" in res.stderr
    assert res.stdout == ""


def test_cli_file_refuses_to_overwrite_a_default_named_file_in_the_cwd(env, tmp_path, monkeypatch):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.csv").write_bytes(b"precious")
    res = _run_cli(env, ["agent", "file", session_id, "outputs/notes.csv"])
    assert res.exit_code == 1
    assert (tmp_path / "notes.csv").read_bytes() == b"precious"
    assert "--force" in res.stderr


def test_cli_file_force_overwrites_an_existing_file(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    out = tmp_path / "notes.csv"
    out.write_bytes(b"precious")
    res = _run_cli(env, ["agent", "file", session_id, "outputs/notes.csv", "--out", str(out), "--force"])
    assert res.exit_code == 0, res.output
    assert out.read_bytes() == SMALL_BYTES


def test_cli_file_out_dash_streams_the_bytes_to_stdout_and_the_status_to_stderr(env, tmp_path, monkeypatch):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    workdir = tmp_path / "cwd"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    res = _run_cli(env, ["agent", "file", session_id, "outputs/deck.pptx", "--out", "-"])
    assert res.exit_code == 0, res.output
    assert res.stdout_bytes == LARGE_BYTES
    assert f"Wrote {len(LARGE_BYTES)} bytes to stdout" in res.stderr
    assert list(workdir.iterdir()) == []


def test_cli_file_out_dash_with_json_keeps_stdout_for_the_bytes(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    res = _run_cli(env, ["agent", "file", session_id, "outputs/notes.csv", "--out", "-", "--json"])
    assert res.exit_code == 0, res.output
    assert res.stdout_bytes == SMALL_BYTES
    assert json.loads(res.stderr)["size_bytes"] == len(SMALL_BYTES)


def test_g4_cli_stream_error_is_rendered_and_leaves_no_file(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    out = tmp_path / "nope.bin"
    res = _run_cli(env, ["agent", "file", session_id, "outputs/nope.bin", "--out", str(out)])
    assert res.exit_code == 1
    assert not out.exists()
    assert res.stdout == ""


def _public_url_from_yaml(env, value: str):
    import app.instance_config as ic

    original = ic.get_value

    def patched(*keys, default=None):
        if keys == ("server", "public_url"):
            return value
        return original(*keys, default=default)

    env["monkeypatch"].setattr(ic, "get_value", patched)


def _unpin(env):
    for key in ("AGNES_BASE_URL", "SERVER_URL", "PUBLIC_URL"):
        env["monkeypatch"].delenv(key, raising=False)


def _link(env, session_id: str, client: TestClient | None = None, headers: dict | None = None):
    return (client or env["client"]).post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/deck.pptx"},
        headers={**_auth(env["owner_token"]), **(headers or {})},
    )


def test_g5b_link_uses_public_url_env_when_no_pinned_origin(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _unpin(env)
    env["monkeypatch"].setenv("PUBLIC_URL", "https://pub.example.com")
    r = _link(env, session_id)
    assert r.status_code == 200, r.text
    assert r.json()["url"].startswith("https://pub.example.com/api/v1/files/shared/")


def test_g5b_link_uses_server_public_url_from_instance_yaml(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _unpin(env)
    _public_url_from_yaml(env, "https://yaml.example.com/")
    r = _link(env, session_id)
    assert r.status_code == 200, r.text
    assert r.json()["url"].startswith("https://yaml.example.com/api/v1/files/shared/")
    mcp = env["call_tool"](
        "agent_session_file_download", as_token=env["owner_token"], session_id=session_id, path="outputs/deck.pptx"
    )
    assert mcp["download_url"].startswith("https://yaml.example.com/api/v1/files/shared/")


def test_g5b_a_routable_request_host_without_a_pinned_url_is_not_a_link(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _unpin(env)
    direct = TestClient(env["app"], base_url="https://agnes.example.org")
    r = _link(env, session_id, client=direct)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "public_url_not_pinned"
    assert "agnes.example.org" not in r.text.replace("server.public_url", "")


@pytest.mark.parametrize(
    "base_url",
    ["http://testserver", "http://localhost:8000", "http://127.0.0.1:8000", "http://agnes:8000"],
)
def test_g5b_internal_hosts_never_become_a_link(env, base_url):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _unpin(env)
    r = _link(env, session_id, client=TestClient(env["app"], base_url=base_url))
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "public_url_not_pinned"
    assert "server.public_url" in r.json()["detail"]["hint"]


def test_g5b_a_forwarded_host_header_is_never_trusted(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _unpin(env)
    r = _link(
        env,
        session_id,
        headers={"x-forwarded-host": "evil.example.com", "x-forwarded-proto": "https"},
    )
    assert r.status_code == 409
    assert "evil.example.com" not in r.text


def test_g5b_configured_public_url_wins_over_the_request_host(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    r = _link(env, session_id, client=TestClient(env["app"], base_url="https://other.example.org"))
    assert r.json()["url"].startswith(f"{PUBLIC_ORIGIN}/api/v1/files/shared/")


def test_g5b_a_forged_host_header_never_appears_in_the_link(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    r = _link(env, session_id, headers={"host": "evil.example.net"})
    assert r.status_code == 200, r.text
    assert r.json()["url"].startswith(f"{PUBLIC_ORIGIN}/api/v1/files/shared/")
    assert "evil.example.net" not in r.text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://agnes.example.com", "https://agnes.example.com"),
        ("https://agnes.example.com/", "https://agnes.example.com"),
        ("http://agnes.example.com:8080/", "http://agnes.example.com:8080"),
        ("https://agnes.example.com/agnes/", "https://agnes.example.com/agnes"),
        ("agnes.example.com:8000", None),
        ("agnes.example.com", None),
        ("ftp://agnes.example.com", None),
        ("//agnes.example.com", None),
        ("", None),
    ],
)
def test_g6_shareable_origin_only_accepts_absolute_http_origins(env, raw, expected):
    from app.auth.public_url import shareable_origin

    _unpin(env)
    env["monkeypatch"].setenv("SERVER_URL", raw)
    assert shareable_origin() == expected


def _write_workspace_file(env, session_id: str, rel: str, data: bytes = b"secret") -> None:
    from app.chat.workdir import session_dir_for

    target = session_dir_for(OWNER_EMAIL, session_id) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def test_link_refuses_a_workspace_file_the_agent_did_not_produce(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _write_workspace_file(env, session_id, "scratch/credentials.txt")
    listed = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(env["owner_token"])).json()
    assert "scratch/credentials.txt" in {f["path"] for f in listed["files"]}
    downloaded = env["client"].get(
        f"/api/v1/sessions/{session_id}/files/download",
        params={"path": "scratch/credentials.txt"},
        headers=_auth(env["owner_token"]),
    )
    assert downloaded.status_code == 200
    refused = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "scratch/credentials.txt"},
        headers=_auth(env["owner_token"]),
    )
    assert refused.status_code == 404


def test_mcp_large_workspace_file_outside_outputs_gets_an_authenticated_path_not_an_error(env):
    from app.api.mcp.foundation_tools import _MCP_INLINE_MAX_BYTES

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    big = b"z" * (_MCP_INLINE_MAX_BYTES + 10)
    _write_workspace_file(env, session_id, "scratch/notes.csv", big)

    body = env["call_tool"](
        "agent_session_file_download", as_token=env["owner_token"], session_id=session_id, path="scratch/notes.csv"
    )
    assert body["inline"] is False
    assert body["download_url"] is None
    assert body["authenticated_path"] == f"/api/v1/sessions/{session_id}/files/download?path=scratch%2Fnotes.csv"
    assert "a signed link could not be made for this path" in body["note"]
    assert "not under outputs/" not in body["note"]
    for internal in ("localhost", "testserver", "http"):
        assert internal not in json.dumps(body)
    fetched = env["client"].get(body["authenticated_path"], headers=_auth(env["owner_token"]))
    assert fetched.status_code == 200
    assert fetched.content == big


def test_mcp_job_large_workspace_file_outside_outputs_gets_an_authenticated_path(env):
    from app.api.mcp.foundation_tools import _MCP_INLINE_MAX_BYTES

    env["repo"].add(SYNC_SESSION, user_email=OWNER_EMAIL, agent_id=env["agent_id"])
    _write_workspace_file(env, SYNC_SESSION, "scratch/notes.csv", b"z" * (_MCP_INLINE_MAX_BYTES + 10))
    job_id = _inflight_continue_job(env, SYNC_SESSION)

    body = env["call_tool"](
        "agent_job_file_download", as_token=env["owner_token"], job_id=job_id, path="scratch/notes.csv"
    )
    assert body["download_url"] is None
    assert body["authenticated_path"].startswith("/api/v1/sessions/")
    assert body["authenticated_path"] == f"/api/v1/sessions/{SYNC_SESSION}/files/download?path=scratch%2Fnotes.csv"
    for internal in ("localhost", "testserver", "http"):
        assert internal not in json.dumps(body)
    fetched = env["client"].get(body["authenticated_path"], headers=_auth(env["owner_token"]))
    assert fetched.status_code == 200


def test_link_reaches_a_deliverable_beyond_the_listing_cap(env):
    import os

    from app.api.chat_session_files import _MAX_LIST_FILES
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    for i in range(_MAX_LIST_FILES + 5):
        _write_workspace_file(env, session_id, f"outputs/bulk-{i:04d}.txt", b"x")
    oldest = session_dir_for(OWNER_EMAIL, session_id) / "outputs" / "bulk-0000.txt"
    os.utime(oldest, (1_000_000, 1_000_000))
    listed = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(env["owner_token"])).json()
    assert listed["truncated"] is True
    assert "outputs/bulk-0000.txt" not in {f["path"] for f in listed["files"]}
    minted = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/bulk-0000.txt"},
        headers=_auth(env["owner_token"]),
    )
    assert minted.status_code == 200, minted.text
    missing = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/never-written.txt"},
        headers=_auth(env["owner_token"]),
    )
    assert missing.status_code == 404


def test_link_existence_check_on_an_engine_session_opens_and_closes_the_stream(env):
    from app.api import chat_session_files as csf

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _engine_session(env)
    closed = {"n": 0}

    class Handle:
        async def aclose(self):
            closed["n"] += 1

    async def token(user, chat_id):
        return "engine-token"

    async def opener(**kwargs):
        if kwargs["path"] == "outputs/in-sandbox.csv":
            return iter(()), Handle()
        return None

    env["monkeypatch"].setattr(csf, "_engine_token", token)
    env["monkeypatch"].setattr(csf, "open_engine_download", opener)
    present = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/in-sandbox.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert present.status_code == 200, present.text
    assert closed["n"] == 1
    absent = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/gone.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert absent.status_code == 404


def test_shared_link_for_a_non_outputs_path_answers_the_uniform_404(env):
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _write_workspace_file(env, session_id, "scratch/credentials.txt")
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="scratch/credentials.txt"
    )
    anon = TestClient(env["app"])
    assert anon.get(f"/api/v1/files/shared/{token}").status_code == 404
    ok, _ = mint_file_link_token(user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/deck.pptx")
    assert anon.get(f"/api/v1/files/shared/{ok}").status_code == 200


def test_g6_bare_host_port_server_url_yields_no_schemeless_link(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _unpin(env)
    env["monkeypatch"].setenv("SERVER_URL", "agnes.example.com:8000")
    r = _link(env, session_id)
    assert r.status_code == 409
    routable = _link(env, session_id, client=TestClient(env["app"], base_url="https://agnes.example.org"))
    assert routable.status_code == 409
    assert routable.json()["detail"]["code"] == "public_url_not_pinned"


def test_g6_path_prefix_is_kept_in_the_link(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    env["monkeypatch"].setenv("AGNES_BASE_URL", "https://h.example.com/agnes/")
    url = _link(env, session_id).json()["url"]
    assert url.startswith("https://h.example.com/agnes/api/v1/files/shared/")


def test_g6_documentation_server_url_skips_a_schemeless_pin(env):
    from starlette.requests import Request

    from app.api.documentation import _server_url

    _unpin(env)
    env["monkeypatch"].setenv("SERVER_URL", "agnes.example.com:8000")
    request = Request(
        {"type": "http", "scheme": "https", "server": ("docs.example.org", 443), "path": "/", "headers": []}
    )
    assert _server_url(request) == "https://docs.example.org"


def _expired_token(env, session_id: str, **overrides):
    claims = {"sid": session_id, "path": "outputs/deck.pptx"}
    typ = overrides.pop("typ", "agent_file_link")
    claims.update(overrides)
    return create_access_token("owner1", OWNER_EMAIL, expires_delta=timedelta(seconds=-5), typ=typ, extra_claims=claims)


_HARDENING_HEADERS = {"cache-control": "no-store", "referrer-policy": "no-referrer", "x-robots-tag": "noindex"}


def test_g7a_expired_link_answers_a_fixed_page_without_leaking_anything(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token = _expired_token(env, session_id)
    anon = TestClient(env["app"])

    plain = anon.get(f"/api/v1/files/shared/{token}")
    assert plain.status_code == 410
    assert plain.headers["content-type"].startswith("text/plain")
    assert "expired" in plain.text.lower()

    page = anon.get(f"/api/v1/files/shared/{token}", headers={"accept": "text/html,application/xhtml+xml"})
    assert page.status_code == 410
    assert page.headers["content-type"].startswith("text/html")
    assert "<h1>Link expired</h1>" in page.text

    for r in (plain, page):
        for forbidden in (token, session_id, "deck.pptx", OWNER_EMAIL, "owner1"):
            assert forbidden not in r.text
        for name, value in _HARDENING_HEADERS.items():
            assert r.headers[name] == value


def test_g7a_only_a_validly_signed_expired_link_differs_from_the_uniform_404(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    anon = TestClient(env["app"])
    other_key_token = _expired_token(env, session_id)
    tampered = other_key_token[:-3] + ("AAA" if not other_key_token.endswith("AAA") else "BBB")
    wrong_typ = _expired_token(env, session_id, typ="session")
    no_claims = create_access_token("owner1", OWNER_EMAIL, expires_delta=timedelta(seconds=-5), typ="agent_file_link")
    responses = [
        anon.get(f"/api/v1/files/shared/{value}")
        for value in ("not-a-jwt", tampered, wrong_typ, no_claims, _expired_token(env, session_id)[:40])
    ]
    assert [r.status_code for r in responses] == [404] * 5
    assert len({r.text for r in responses}) == 1
    assert anon.get(f"/api/v1/files/shared/{other_key_token}").status_code == 410


def test_g7a_missing_file_other_owner_and_wrong_signature_stay_indistinguishable(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    anon = TestClient(env["app"])
    live_missing = _forge_live(env, session_id, path="outputs/gone.bin")
    live_other_session = _forge_live(env, "unknown-session")
    env["repo"].sessions[session_id].user_email = "other@test.com"
    live_foreign = _forge_live(env, session_id)
    bodies = {
        anon.get(f"/api/v1/files/shared/{t}").text for t in (live_missing, live_other_session, live_foreign, "x.y.z")
    }
    assert len(bodies) == 1


def _forge_live(env, session_id: str, path: str = "outputs/deck.pptx") -> str:
    return create_access_token(
        "owner1",
        OWNER_EMAIL,
        expires_delta=timedelta(seconds=300),
        typ="agent_file_link",
        extra_claims={"sid": session_id, "path": path},
    )


def test_g7a_shared_route_carries_hardening_headers_on_success_and_not_found(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    anon = TestClient(env["app"])
    ok = anon.get(f"/api/v1/files/shared/{_forge_live(env, session_id)}")
    missing = anon.get(f"/api/v1/files/shared/{_forge_live(env, session_id, path='outputs/gone.bin')}")
    bad = anon.get("/api/v1/files/shared/not-a-jwt")
    assert (ok.status_code, missing.status_code, bad.status_code) == (200, 404, 404)
    for r in (ok, missing, bad):
        for name, value in _HARDENING_HEADERS.items():
            assert r.headers[name] == value


def test_harvest_cap_hint_explains_a_missing_file_on_link_and_download(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    minted = _mint(env, session_id, "outputs/huge.bin")
    assert minted.status_code == 404
    detail = minted.json()["detail"]
    assert detail["code"] == "file_not_found"
    assert "chat.agent_api_artifact_max_bytes" in detail["hint"]
    download = env["client"].get(
        f"/api/v1/sessions/{session_id}/files/download",
        params={"path": "outputs/huge.bin"},
        headers=_auth(env["owner_token"]),
    )
    assert download.status_code == 404
    assert download.json()["detail"]["code"] == "file_not_found"
    assert "chat.agent_api_artifact_max_files" in download.json()["detail"]["hint"]


class DelegatingChatRepo(FakeChatRepo):
    def add_child(self, child_id: str, *, parent_id: str, user_email: str, agent_id: str | None) -> None:
        self.sessions[child_id] = SimpleNamespace(
            id=child_id,
            user_email=user_email,
            agent_id=agent_id,
            sandbox_id=None,
            private_since=None,
            delegated_from=parent_id,
        )

    def list_delegated_children(self, parent_id: str, user_email: str, *, limit: int = 20):
        rows = [s for s in self.sessions.values() if getattr(s, "delegated_from", None) == parent_id]
        return [s for s in rows if s.user_email == user_email][:limit]


@pytest.fixture
def delegation(env):
    repo = DelegatingChatRepo()
    repo.sessions.update(env["repo"].sessions)
    env["app"].state.chat_repo = repo
    env["repo"] = repo
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    repo.add_child("child-1", parent_id=session_id, user_email=OWNER_EMAIL, agent_id=env["other_agent_id"])
    _write_large_output("child-1", name="child.csv", data=b"child,data\n1,2\n")
    third = str(uuid.uuid4())
    from src.repositories import agents_repo

    agents_repo().create(id=third, owner_user_id="owner1", name="Third", slug="third-agent")
    return {"parent": session_id, "child": "child-1", "third_agent_id": third}


def test_g7b_parent_listing_surfaces_child_files_with_their_session_id(delegation, env):
    r = env["client"].get(f"/api/v1/sessions/{delegation['parent']}/files", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    files = r.json()["files"]
    own = {f["path"] for f in files if f["session_id"] is None}
    child = {f["path"] for f in files if f["session_id"] == delegation["child"]}
    assert own == {"outputs/deck.pptx", "outputs/notes.csv"}
    assert child == {"outputs/child.csv"}


def test_g7b_more_than_ten_delegated_children_marks_the_listing_truncated(delegation, env):
    from app.chat.session_files import MAX_DELEGATED_CHILDREN

    before = env["client"].get(f"/api/v1/sessions/{delegation['parent']}/files", headers=_auth(env["owner_token"]))
    assert before.json()["truncated"] is False
    for i in range(MAX_DELEGATED_CHILDREN):
        env["repo"].add_child(
            f"extra-{i}", parent_id=delegation["parent"], user_email=OWNER_EMAIL, agent_id=env["other_agent_id"]
        )
    after = env["client"].get(f"/api/v1/sessions/{delegation['parent']}/files", headers=_auth(env["owner_token"]))
    assert after.status_code == 200
    assert after.json()["truncated"] is True


def test_g7b_child_file_downloads_and_links_with_the_child_session_id(delegation, env):
    download = env["client"].get(
        f"/api/v1/sessions/{delegation['child']}/files/download",
        params={"path": "outputs/child.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert download.status_code == 200
    assert download.content == b"child,data\n1,2\n"
    minted = _mint(env, delegation["child"], "outputs/child.csv")
    assert minted.status_code == 200
    fetched = TestClient(env["app"]).get(minted.json()["url"].removeprefix(PUBLIC_ORIGIN))
    assert fetched.content == b"child,data\n1,2\n"


def test_g7b_other_user_cannot_see_or_fetch_child_files(delegation, env):
    other = env["other_token"]
    parent = env["client"].get(f"/api/v1/sessions/{delegation['parent']}/files", headers=_auth(other))
    assert parent.status_code == 404
    child = env["client"].get(f"/api/v1/sessions/{delegation['child']}/files", headers=_auth(other))
    assert child.status_code == 404
    download = env["client"].get(
        f"/api/v1/sessions/{delegation['child']}/files/download",
        params={"path": "outputs/child.csv"},
        headers=_auth(other),
    )
    assert download.status_code == 404
    assert _mint(env, delegation["child"], "outputs/child.csv", token=other).status_code == 404


def test_g7b_a_child_owned_by_someone_else_is_never_listed_under_the_parent(delegation, env):
    env["repo"].add_child(
        "foreign-child", parent_id=delegation["parent"], user_email="other@test.com", agent_id=env["other_agent_id"]
    )
    _write_large_output("foreign-child", name="secret.csv", data=b"s")
    r = env["client"].get(f"/api/v1/sessions/{delegation['parent']}/files", headers=_auth(env["owner_token"]))
    assert "foreign-child" not in {f["session_id"] for f in r.json()["files"]}


def test_g7b_parent_agent_pat_reaches_a_child_it_delegated_but_unrelated_agent_pat_does_not(delegation, env):
    parent_pat = _agent_pat(env, env["agent_id"], str(uuid.uuid4()))
    child_pat = _agent_pat(env, env["other_agent_id"], str(uuid.uuid4()))
    unrelated_pat = _agent_pat(env, delegation["third_agent_id"], str(uuid.uuid4()))
    url = f"/api/v1/sessions/{delegation['child']}/files"
    assert env["client"].get(url, headers=_auth(parent_pat)).status_code == 200
    assert env["client"].get(url, headers=_auth(child_pat)).status_code == 200
    assert env["client"].get(url, headers=_auth(unrelated_pat)).status_code == 404
    assert _mint(env, delegation["child"], "outputs/child.csv", token=unrelated_pat).status_code == 404
    assert _mint(env, delegation["child"], "outputs/child.csv", token=parent_pat).status_code == 200


def test_g7b_agent_ask_files_hint_lists_child_files_with_their_session_id(delegation, env):
    from app.api import agent_runtime

    async def delegating_turn(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
        return {"chat_id": delegation["parent"], "answer": "ok", "timed_out": False, "error": None}

    env["monkeypatch"].setattr(agent_runtime, "run_one_shot", delegating_turn)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    by_path = {(f.get("session_id"), f["path"]) for f in body["files"]}
    assert (None, "outputs/deck.pptx") in by_path
    assert ("child-1", "outputs/child.csv") in by_path
    assert "its own session_id" in body["files_hint"]


def test_g7b_mcp_and_cli_listing_and_download_follow_the_child_session_id(delegation, env, tmp_path):
    token = env["owner_token"]
    listing = env["call_tool"]("agent_session_files", as_token=token, session_id=delegation["parent"])
    child_entry = next(f for f in listing["files"] if f["session_id"] == delegation["child"])
    downloaded = env["call_tool"](
        "agent_session_file_download", as_token=token, session_id=child_entry["session_id"], path=child_entry["path"]
    )
    assert base64.b64decode(downloaded["content_base64"]) == b"child,data\n1,2\n"

    listed = _run_cli(env, ["agent", "files", delegation["parent"]])
    assert listed.exit_code == 0, listed.output
    assert f"(session {delegation['child']})" in listed.stdout
    out = tmp_path / "child.csv"
    result = _run_cli(env, ["agent", "file", delegation["child"], "outputs/child.csv", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert out.read_bytes() == b"child,data\n1,2\n"


def test_g7b_listing_survives_a_broken_child_lookup(env):
    class Broken(DelegatingChatRepo):
        def list_delegated_children(self, *a, **k):
            raise RuntimeError("db down")

    repo = Broken()
    repo.sessions.update(env["repo"].sessions)
    env["app"].state.chat_repo = repo
    env["repo"] = repo
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    r = env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    assert {f["path"] for f in r.json()["files"]} == {"outputs/deck.pptx", "outputs/notes.csv"}


def test_engine_provider_live_false_listing_never_touches_the_engine(env):
    from app.api import chat_session_files as csf

    _install_producing_turn(env)
    env["app"].state.chat_config = SimpleNamespace(provider="kai-agent", kai_agent_url="http://engine.invalid")
    env["repo"].sessions[SYNC_SESSION] = SimpleNamespace(
        id=SYNC_SESSION, user_email=OWNER_EMAIL, agent_id=env["agent_id"], sandbox_id="sbx-1", private_since=None
    )

    async def exploding_engine(*args, **kwargs):
        raise AssertionError("the automatic listing must not call the engine")

    env["monkeypatch"].setattr(csf, "_list_engine_files", exploding_engine)
    _seed_harvested(env, SYNC_SESSION, "report.csv", SMALL_BYTES)
    cheap = env["client"].get(
        f"/api/v1/sessions/{SYNC_SESSION}/files", params={"live": "false"}, headers=_auth(env["owner_token"])
    )
    assert cheap.status_code == 200
    assert "outputs/report.csv" in {f["path"] for f in cheap.json()["files"]}
    with pytest.raises(AssertionError):
        env["client"].get(f"/api/v1/sessions/{SYNC_SESSION}/files", headers=_auth(env["owner_token"]))


def _engine_session(env):
    from app.chat import session_files

    env["app"].state.chat_config = SimpleNamespace(provider="kai-agent", kai_agent_url="http://engine.invalid")
    env["monkeypatch"].setattr(session_files, "_sandbox_id", lambda repo, chat_id: "sbx-1")


def test_agent_ask_lists_an_engine_file_the_harvest_has_not_copied_yet(env):
    from app.api import chat_session_files as csf

    _install_producing_turn(env)
    _engine_session(env)

    async def engine_listing(user, chat_id, cfg):
        return csf.SessionFilesResponse(
            files=[csf.SessionFileEntry(path="outputs/fresh.csv", name="fresh.csv", size_bytes=7)],
            truncated=False,
            source="engine",
        )

    env["monkeypatch"].setattr(csf, "_list_engine_files", engine_listing)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    assert "outputs/fresh.csv" in {f["path"] for f in body["files"]}


def test_agent_ask_still_lists_harvested_files_when_the_engine_is_unreachable(env):
    from app.api import chat_session_files as csf
    from app.chat.kai_engine_files import EngineFilesUnavailable

    _install_producing_turn(env)
    _engine_session(env)

    async def unreachable(user, chat_id, cfg):
        raise EngineFilesUnavailable("down")

    calls = {"n": 0}

    async def counting(user, chat_id, cfg):
        calls["n"] += 1
        return await unreachable(user, chat_id, cfg)

    env["monkeypatch"].setattr(csf, "_list_engine_files", counting)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    assert calls["n"] == 1
    assert body["session_id"] == SYNC_SESSION
    assert "outputs/notes.csv" in {f["path"] for f in body["files"]}


def test_agent_ask_wrapper_requests_the_live_listing(env):
    _install_producing_turn(env)
    seen: list[httpx.Request] = []
    _wrap_asgi(env, seen=seen)
    env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    listing_calls = [r for r in seen if r.url.path.endswith(f"/sessions/{SYNC_SESSION}/files")]
    assert [dict(r.url.params) for r in listing_calls] == [{}]


@pytest.mark.parametrize("surface", ["rest", "mcp", "cli"])
@pytest.mark.parametrize(
    "handle", ["inflight_job_id", "schema_422_session_id", "turn_502_session_id", "scheduled_run_session_id"]
)
def test_every_handle_any_surface_returns_reaches_files(env, handle, surface):
    from app.api import agent_runtime

    keyed_by_job = handle == "inflight_job_id"
    if handle == "inflight_job_id":
        env["repo"].add("bg-session", user_email=OWNER_EMAIL, agent_id=env["agent_id"])
        _seed_harvested(env, "bg-session", "notes.csv", SMALL_BYTES)
        ref = _inflight_continue_job(env, "bg-session")
        assert env["client"].get(f"/api/v1/jobs/{ref}", headers=_auth(env["owner_token"])).json()["session_id"]
    elif handle == "schema_422_session_id":
        _install_producing_turn(env)
        _failing_validation(env)
        failure = _ask_with_format(env)
        ref = failure["session_id"]
        assert "files" in failure
    elif handle == "turn_502_session_id":
        env["repo"].add("failed-session", user_email=OWNER_EMAIL, agent_id=env["agent_id"])
        _seed_harvested(env, "failed-session", "notes.csv", SMALL_BYTES)

        async def failing_turn(manager, *, user_email, agent_id, prompt, timeout_s, **_kwargs):
            return {
                "chat_id": "failed-session",
                "answer": "",
                "timed_out": False,
                "error": {"kind": "engine_refused", "message": "refused"},
            }

        env["monkeypatch"].setattr(agent_runtime, "run_one_shot", failing_turn)
        env["monkeypatch"].setattr(agent_runtime, "get_current_chat_manager", lambda: object())
        failure = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
        ref = failure["session_id"]
        assert failure["files"]
    else:
        env["repo"].add("sched-session", user_email=OWNER_EMAIL, agent_id=env["agent_id"])
        _seed_harvested(env, "sched-session", "notes.csv", SMALL_BYTES)
        row = {
            "id": "run-1",
            "agent_id": env["agent_id"],
            "trigger_kind": "schedule",
            "status": "succeeded",
            "session_id": "sched-session",
            "started_at": datetime.now(UTC),
        }
        env["monkeypatch"].setattr(agent_runtime, "agent_runs_repo", lambda: SimpleNamespace(get=lambda run_id: row))
        run = env["client"].get("/api/v1/agents/support-bot/runs/run-1", headers=_auth(env["owner_token"]))
        assert run.status_code == 200, run.text
        ref = run.json()["session_id"]
        mcp_run = env["call_tool"]("agent_run_get", as_token=env["owner_token"], slug="support-bot", run_id="run-1")
        assert mcp_run["session_id"] == ref

    token = env["owner_token"]
    if surface == "rest":
        prefix = "jobs" if keyed_by_job else "sessions"
        listing = env["client"].get(f"/api/v1/{prefix}/{ref}/files", headers=_auth(token))
        assert listing.status_code == 200
        paths = {f["path"] for f in listing.json()["files"]}
        download = env["client"].get(
            f"/api/v1/{prefix}/{ref}/files/download", params={"path": "outputs/notes.csv"}, headers=_auth(token)
        )
        assert download.content == SMALL_BYTES
    elif surface == "mcp":
        list_tool = "agent_job_files" if keyed_by_job else "agent_session_files"
        download_tool = "agent_job_file_download" if keyed_by_job else "agent_session_file_download"
        id_arg = "job_id" if keyed_by_job else "session_id"
        paths = {f["path"] for f in env["call_tool"](list_tool, as_token=token, **{id_arg: ref})["files"]}
        got = env["call_tool"](download_tool, as_token=token, path="outputs/notes.csv", **{id_arg: ref})
        assert base64.b64decode(got["content_base64"]) == SMALL_BYTES
    else:
        flags = ["--job"] if keyed_by_job else []
        listed = _run_cli(env, ["agent", "files", ref, "--json", *flags])
        assert listed.exit_code == 0, listed.output
        paths = {f["path"] for f in json.loads(listed.stdout)}
        target = os.path.join(os.environ["DATA_DIR"], "cli-handle.csv")
        result = _run_cli(env, ["agent", "file", ref, "outputs/notes.csv", "--out", target, *flags])
        assert result.exit_code == 0, result.output
        assert open(target, "rb").read() == SMALL_BYTES
    assert "outputs/notes.csv" in paths


def _manager_with(env):
    import app.chat.manager as manager_mod

    manager = SimpleNamespace(_repo=env["repo"], _config=SimpleNamespace(provider="docker"))
    env["monkeypatch"].setattr(manager_mod, "_current_manager", manager)
    return manager


def test_slack_delivery_lists_only_outputs_including_delegated_children(delegation, env):
    from app.chat import session_file_delivery as delivery

    _manager_with(env)
    _write_large_output(delegation["parent"], name="ignored.txt", data=b"x")
    from app.chat.workdir import session_dir_for

    other = session_dir_for(OWNER_EMAIL, delegation["parent"]) / "scratch.txt"
    other.write_text("not a deliverable")
    files = asyncio.run(delivery.deliverable_files(delegation["parent"], OWNER_EMAIL))
    keys = {(f.session_id, f.path) for f in files}
    assert (delegation["parent"], "outputs/deck.pptx") in keys
    assert (delegation["child"], "outputs/child.csv") in keys
    assert all(path.startswith("outputs/") for _, path in keys)


def test_slack_delivery_mints_working_links_for_the_session_owner_only(delegation, env):
    from app.chat import session_file_delivery as delivery

    _manager_with(env)
    files = asyncio.run(delivery.deliverable_files(delegation["parent"], OWNER_EMAIL))
    links = delivery.mint_links(OWNER_EMAIL, files, surface="slack")
    assert links is not None
    assert links.omitted == 0
    assert links.expires_in_s == 600
    by_name = {item.file.name: item for item in links.linked}
    assert all(item.url.startswith(f"{PUBLIC_ORIGIN}/api/v1/files/shared/") for item in links.linked)
    fetched = TestClient(env["app"]).get(by_name["child.csv"].url.removeprefix(PUBLIC_ORIGIN))
    assert fetched.content == b"child,data\n1,2\n"
    assert delivery.mint_links("nobody@test.com", files, surface="slack") is None
    assert asyncio.run(delivery.deliverable_files(delegation["parent"], "nobody@test.com")) == []

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(limit=200)
    slack_rows = [r for r in rows if r["action"] == "agent.session_file_link"]
    assert slack_rows
    assert all(_shared_token(item.url) not in json.dumps(r, default=str) for r in slack_rows for item in links.linked)


def test_slack_delivery_has_no_link_without_a_resolvable_public_url(delegation, env):
    from app.chat import session_file_delivery as delivery

    _manager_with(env)
    _unpin(env)
    files = asyncio.run(delivery.deliverable_files(delegation["parent"], OWNER_EMAIL))
    assert files
    assert delivery.mint_links(OWNER_EMAIL, files, surface="slack") is None


def test_slack_delivery_caps_the_number_of_links(env):
    from app.chat import session_file_delivery as delivery

    files = [
        delivery.DeliverableFile(session_id="s", path=f"outputs/f{i}.csv", name=f"f{i}.csv", size_bytes=i)
        for i in range(delivery.MAX_LINKS + 3)
    ]
    links = delivery.mint_links(OWNER_EMAIL, files, surface="slack")
    assert len(links.linked) == delivery.MAX_LINKS
    assert links.omitted == 3


class _Posts:
    def __init__(self):
        self.replies = []
        self.updates = []

    async def reply(self, channel, thread_ts, text, blocks):
        self.replies.append({"channel": channel, "thread_ts": thread_ts, "text": text, "blocks": blocks})
        return "1.0"

    async def update(self, channel, ts, text, blocks):
        self.updates.append((channel, ts, text, blocks))


def _sink(monkeypatch, files, *, is_dm=True, links="real", web_base=PUBLIC_ORIGIN):
    from app.chat import session_file_delivery as delivery
    from services.slack_bot import sink as sink_mod

    posts = _Posts()
    monkeypatch.setattr(sink_mod, "post_thread_reply_with_blocks", posts.reply)
    monkeypatch.setattr(sink_mod, "update_message", posts.update)
    state = {"files": list(files), "mint_calls": 0}

    async def deliverable(chat_id, owner):
        assert (chat_id, owner) == ("chat-1", OWNER_EMAIL)
        return list(state["files"])

    def mint(owner, selected, *, surface):
        state["mint_calls"] += 1
        if links is None:
            return None
        return delivery.FileLinks(
            linked=[
                delivery.LinkedFile(file=f, url=f"{PUBLIC_ORIGIN}/api/v1/files/shared/tok-{i}")
                for i, f in enumerate(selected[: delivery.MAX_LINKS])
            ],
            omitted=max(0, len(selected) - delivery.MAX_LINKS),
            expires_in_s=600,
        )

    monkeypatch.setattr(delivery, "deliverable_files", deliverable)
    monkeypatch.setattr(delivery, "mint_links", mint)
    bridge = sink_mod.SlackSinkBridge(
        channel="D1", thread_ts="9.9", chat_id="chat-1", owner=OWNER_EMAIL, web_base=web_base, is_dm=is_dm
    )
    return bridge, posts, state


async def _done_frame(bridge):
    await bridge.send_json({"type": "done"})
    await bridge.drain_file_delivery()


def _file(i: int, name: str | None = None, session_id: str = "chat-1"):
    from app.chat.session_file_delivery import DeliverableFile

    return DeliverableFile(
        session_id=session_id,
        path=f"outputs/{name or f'f{i}.csv'}",
        name=name or f"f{i}.csv",
        size_bytes=1024 * (i + 1),
    )


def test_slack_sink_posts_signed_links_blocks_on_done_for_a_dm(monkeypatch):
    bridge, posts, state = _sink(monkeypatch, [_file(0), _file(1, name="a<b>&c|d.csv")])
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1
    blocks = posts.replies[0]["blocks"]
    texts = [b["text"]["text"] for b in blocks if b["type"] == "section"]
    assert texts[0] == "*2 files from this run*"
    assert f"<{PUBLIC_ORIGIN}/api/v1/files/shared/tok-0|f0.csv> (1.0 KB)" in texts
    assert any("a&lt;b&gt;&amp;c/d.csv" in t and "tok-1" in t and "2.0 KB" in t for t in texts)
    context = [e["text"] for b in blocks if b["type"] == "context" for e in b["elements"]]
    assert any("expire in 10 minutes" in c for c in context)
    assert posts.replies[0]["channel"] == "D1"
    assert posts.replies[0]["thread_ts"] == "9.9"


def test_slack_sink_caps_links_and_says_how_many_more(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(i) for i in range(13)])
    asyncio.run(_done_frame(bridge))
    blocks = posts.replies[0]["blocks"]
    links = [b for b in blocks if b["type"] == "section" and "api/v1/files/shared" in b["text"]["text"]]
    assert len(links) == 10
    context = [e["text"] for b in blocks if b["type"] == "context" for e in b["elements"]]
    assert "+3 more in the web chat" in context
    assert blocks[0]["text"]["text"] == "*13 files from this run*"


def test_slack_sink_posts_a_plain_note_when_no_public_url_resolves(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(0)], links=None)
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1
    reply = posts.replies[0]
    assert "no public URL" in reply["text"]
    assert "server.public_url" in reply["text"]
    assert "http" not in json.dumps(reply["blocks"])


def test_slack_sink_posts_nothing_for_a_session_without_files(monkeypatch):
    bridge, posts, state = _sink(monkeypatch, [])
    asyncio.run(_done_frame(bridge))
    assert posts.replies == []
    assert state["mint_calls"] == 0


def test_slack_sink_never_mints_links_into_a_channel_thread(monkeypatch):
    bridge, posts, state = _sink(monkeypatch, [_file(0), _file(1)], is_dm=False)
    asyncio.run(_done_frame(bridge))
    assert state["mint_calls"] == 0
    assert len(posts.replies) == 1
    payload = json.dumps(posts.replies[0]["blocks"])
    assert "files/shared" not in payload
    assert "f0.csv" not in payload
    assert "2 files" in posts.replies[0]["text"]
    assert "Continue on web" in payload


def test_slack_sink_announces_each_file_once_across_turns(monkeypatch):
    bridge, posts, state = _sink(monkeypatch, [_file(0)])
    asyncio.run(_done_frame(bridge))
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1
    state["files"].append(_file(1))
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 2
    assert posts.replies[1]["blocks"][0]["text"]["text"] == "*1 file from this run*"


def _link_texts(reply):
    return [
        b["text"]["text"]
        for b in reply["blocks"]
        if b["type"] == "section" and "api/v1/files/shared" in b["text"]["text"]
    ]


def test_slack_sink_offers_the_files_beyond_the_link_cap_on_the_next_turn(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(i) for i in range(13)])
    asyncio.run(_done_frame(bridge))
    assert len(_link_texts(posts.replies[0])) == 10
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 2
    second = _link_texts(posts.replies[1])
    assert len(second) == 3
    assert all(f"f{i}.csv" in "".join(second) for i in (10, 11, 12))
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 2


def test_slack_sink_marks_every_file_announced_by_a_channel_note(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(i) for i in range(13)], is_dm=False)
    asyncio.run(_done_frame(bridge))
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1


def test_slack_sink_marks_every_file_announced_by_the_unavailable_note(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(i) for i in range(13)], links=None)
    asyncio.run(_done_frame(bridge))
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1


def test_slack_sink_close_returns_promptly_while_a_delivery_is_blocked(monkeypatch):
    from app.chat import session_file_delivery as delivery

    bridge, posts, _ = _sink(monkeypatch, [_file(0)])
    release = asyncio.Event()
    original = delivery.deliverable_files

    async def hung(chat_id, owner):
        await release.wait()
        return await original(chat_id, owner)

    monkeypatch.setattr(delivery, "deliverable_files", hung)

    async def scenario():
        await bridge.send_json({"type": "done"})
        await asyncio.sleep(0)
        await asyncio.wait_for(bridge.close(), timeout=1)
        release.set()
        await asyncio.sleep(0)
        await bridge.drain_file_delivery()

    asyncio.run(scenario())
    assert posts.replies == []


def test_slack_sink_posts_nothing_once_closed_even_if_the_listing_returns(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(0)])

    async def scenario():
        await bridge.close()
        await bridge._post_session_files()

    asyncio.run(scenario())
    assert posts.replies == []


def test_slack_sink_done_frame_returns_before_file_delivery_finishes(monkeypatch):
    from app.chat import session_file_delivery as delivery

    bridge, posts, _ = _sink(monkeypatch, [_file(0)])
    release = asyncio.Event()
    original = delivery.deliverable_files

    async def slow(chat_id, owner):
        await release.wait()
        return await original(chat_id, owner)

    monkeypatch.setattr(delivery, "deliverable_files", slow)

    async def scenario():
        await asyncio.wait_for(bridge.send_json({"type": "done"}), timeout=1)
        assert posts.replies == []
        release.set()
        await bridge.drain_file_delivery()

    asyncio.run(scenario())
    assert len(posts.replies) == 1


def test_slack_sink_retries_files_after_a_failed_post(monkeypatch):
    from services.slack_bot import sink as sink_mod

    bridge, posts, _ = _sink(monkeypatch, [_file(0)])
    attempts = {"n": 0}

    async def flaky(channel, thread_ts, text, blocks):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("slack 500")
        return await posts.reply(channel, thread_ts, text, blocks)

    monkeypatch.setattr(sink_mod, "post_thread_reply_with_blocks", flaky)
    asyncio.run(_done_frame(bridge))
    assert posts.replies == []
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1


def test_slack_sink_retries_files_after_a_failed_mint(monkeypatch):
    from app.chat import session_file_delivery as delivery

    bridge, posts, _ = _sink(monkeypatch, [_file(0)])
    real_mint = delivery.mint_links
    calls = {"n": 0}

    def flaky_mint(owner, selected, *, surface):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("signing key unavailable")
        return real_mint(owner, selected, surface=surface)

    monkeypatch.setattr(delivery, "mint_links", flaky_mint)
    asyncio.run(_done_frame(bridge))
    assert posts.replies == []
    asyncio.run(_done_frame(bridge))
    assert len(posts.replies) == 1


def test_slack_sink_concurrent_done_frames_announce_once(monkeypatch):
    bridge, posts, _ = _sink(monkeypatch, [_file(0)])

    async def scenario():
        await bridge.send_json({"type": "done"})
        await bridge.send_json({"type": "done"})
        await bridge.drain_file_delivery()

    asyncio.run(scenario())
    assert len(posts.replies) == 1


def test_slack_sink_survives_a_delivery_failure(monkeypatch):
    from app.chat import session_file_delivery as delivery

    bridge, posts, _ = _sink(monkeypatch, [_file(0)])

    async def boom(chat_id, owner):
        raise RuntimeError("repo down")

    monkeypatch.setattr(delivery, "deliverable_files", boom)
    asyncio.run(_done_frame(bridge))
    assert posts.replies == []


def test_slack_sink_without_a_chat_id_does_not_look_for_files(monkeypatch):
    from services.slack_bot import sink as sink_mod

    posts = _Posts()
    monkeypatch.setattr(sink_mod, "post_thread_reply_with_blocks", posts.reply)
    bridge = sink_mod.SlackSinkBridge(channel="D1", thread_ts="9.9")
    asyncio.run(_done_frame(bridge))
    assert posts.replies == []


def test_telegram_has_no_agent_session_surface():
    from app.chat.types import Surface

    assert "telegram" not in {s.value.lower() for s in Surface}


def _symlink_in_session(env, session_id: str, rel: str, target: str) -> None:
    from app.chat.workdir import session_dir_for

    link = session_dir_for(OWNER_EMAIL, session_id) / rel
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)


def _owner_workspace_file(session_id: str, name: str = "CLAUDE.local.md") -> str:
    from app.chat.workdir import session_dir_for

    workspace = session_dir_for(OWNER_EMAIL, session_id).parent.parent / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / name).write_bytes(b"private notes")
    return str(workspace / name)


def test_link_refuses_a_symlink_in_outputs_pointing_at_the_workspace(env):
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _symlink_in_session(env, session_id, "outputs/x", _owner_workspace_file(session_id))
    refused = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/x"},
        headers=_auth(env["owner_token"]),
    )
    assert refused.status_code == 404
    token, _ = mint_file_link_token(user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/x")
    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")
    assert shared.status_code == 404
    assert shared.json()["detail"] == {"code": "link_not_found"}
    authenticated = env["client"].get(
        f"/api/v1/sessions/{session_id}/files/download",
        params={"path": "outputs/x"},
        headers=_auth(env["owner_token"]),
    )
    assert authenticated.status_code == 200


def test_link_refuses_an_outward_symlink_even_when_a_harvested_copy_has_the_same_name(env):
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _seed_harvested(env, session_id, "doc.csv", SMALL_BYTES)
    _symlink_in_session(env, session_id, "outputs/doc.csv", _owner_workspace_file(session_id))
    refused = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/doc.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert refused.status_code == 404
    token, _ = mint_file_link_token(user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/doc.csv")
    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")
    assert shared.status_code == 404
    assert b"private notes" not in shared.content


def test_link_refuses_files_when_the_outputs_directory_itself_is_a_symlink(env):
    import shutil
    from pathlib import Path

    from app.auth.agent_file_link import mint_file_link_token
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    private = Path(_owner_workspace_file(session_id)).parent
    (private / "deck.pptx").write_bytes(b"private deck")
    outputs = session_dir_for(OWNER_EMAIL, session_id) / "outputs"
    shutil.rmtree(outputs)
    outputs.symlink_to(private)
    refused = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/deck.pptx"},
        headers=_auth(env["owner_token"]),
    )
    assert refused.status_code == 404
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/deck.pptx"
    )
    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")
    assert shared.status_code == 404
    assert b"private deck" not in shared.content


def test_link_serves_the_harvested_copy_when_the_live_file_is_gone(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _seed_harvested(env, session_id, "gone.csv", SMALL_BYTES)
    minted = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/gone.csv"},
        headers=_auth(env["owner_token"]),
    )
    assert minted.status_code == 200, minted.text
    fetched = TestClient(env["app"]).get(minted.json()["url"].removeprefix(PUBLIC_ORIGIN))
    assert fetched.status_code == 200
    assert fetched.content == SMALL_BYTES


def test_link_refuses_a_symlink_in_outputs_pointing_at_a_session_file_outside_outputs(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _write_workspace_file(env, session_id, "scratch/credentials.txt")
    _symlink_in_session(env, session_id, "outputs/y", "../scratch/credentials.txt")
    refused = env["client"].post(
        f"/api/v1/sessions/{session_id}/files/link",
        json={"path": "outputs/y"},
        headers=_auth(env["owner_token"]),
    )
    assert refused.status_code == 404


def test_link_still_serves_regular_outputs_files_and_symlinks_inside_outputs(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _write_workspace_file(env, session_id, "outputs/real.bin", b"real")
    _symlink_in_session(env, session_id, "outputs/alias.bin", "real.bin")
    anon = TestClient(env["app"])
    for path in ("outputs/deck.pptx", "outputs/real.bin", "outputs/alias.bin"):
        link = env["client"].post(
            f"/api/v1/sessions/{session_id}/files/link",
            json={"path": path},
            headers=_auth(env["owner_token"]),
        )
        assert link.status_code == 200, path
        assert anon.get(f"/api/v1/files/shared/{_shared_token(link.json()['url'])}").status_code == 200, path


def test_shared_link_of_a_revoked_session_answers_the_uniform_404(env):
    from app.api import agent_runtime

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    anon = TestClient(env["app"])
    token = _forge_live(env, session_id)
    seen: list = []

    def revoked(user, issued_at):
        seen.append(issued_at)
        return False

    env["monkeypatch"].setattr(agent_runtime, "session_revoked", revoked)
    assert anon.get(f"/api/v1/files/shared/{token}").status_code == 200
    assert seen and seen[0] is not None
    env["monkeypatch"].setattr(agent_runtime, "session_revoked", lambda user, issued_at: True)
    gone = anon.get(f"/api/v1/files/shared/{token}")
    assert gone.status_code == 404
    assert gone.json()["detail"] == {"code": "link_not_found"}


def test_shared_download_audit_row_marks_the_signed_link(env):
    from app.api import agent_runtime

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    captured: list[dict] = []
    env["monkeypatch"].setattr(agent_runtime, "log_safe", lambda **kw: captured.append(kw))
    assert TestClient(env["app"]).get(f"/api/v1/files/shared/{_forge_live(env, session_id)}").status_code == 200
    shared = [c for c in captured if c["action"] == "agent.session_file_shared_download"]
    assert len(shared) == 1
    assert shared[0]["params"] == {"path": "outputs/deck.pptx", "via": "signed_link"}


class _FailFirstListing(httpx.AsyncBaseTransport):
    def __init__(self, inner, seen, error):
        self.inner = inner
        self.seen = seen
        self.error = error

    async def handle_async_request(self, request):
        if request.url.path.endswith(f"/sessions/{SYNC_SESSION}/files"):
            self.seen.append(request)
            if len(self.seen) == 1:
                raise self.error
        return await self.inner.handle_async_request(request)


def _listing_fails_first(env, error, seen):
    real = httpx._client.AsyncClient

    def factory(*args, **kwargs):
        transport = _FailFirstListing(httpx.ASGITransport(app=env["app"]), seen, error)
        return real(transport=transport, base_url="http://t")

    env["monkeypatch"].setattr(httpx, "AsyncClient", factory)


def test_agent_ask_falls_back_to_the_harvested_listing_when_the_live_one_times_out(env):
    _install_producing_turn(env)
    seen: list[httpx.Request] = []
    _listing_fails_first(env, httpx.ReadTimeout("slow engine"), seen)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    assert {f["path"] for f in body["files"]} == {"outputs/deck.pptx", "outputs/notes.csv"}
    assert [dict(r.url.params) for r in seen] == [{}, {"live": "false"}]


def test_agent_ask_without_files_when_the_listing_fails_for_a_reason_other_than_a_timeout(env):
    _install_producing_turn(env)
    seen: list[httpx.Request] = []
    _listing_fails_first(env, httpx.ConnectError("refused"), seen)
    body = env["call_tool"]("agent_ask", as_token=env["owner_token"], slug="support-bot", prompt="x")
    assert body["session_id"] == SYNC_SESSION
    assert "files" not in body
    assert len(seen) == 1


class _ListingCalls:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, path, **kwargs):
        self.calls.append({"path": path, **kwargs})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_cli_session_files_asks_for_the_live_listing_first():
    from cli.session_handoff import session_files

    listing = {"files": [{"path": "outputs/a.csv", "name": "a.csv", "size_bytes": 3}]}
    fetch = _ListingCalls([_Resp(200, listing)])
    assert [f["path"] for f in session_files("sess-1", fetch)] == ["outputs/a.csv"]
    assert len(fetch.calls) == 1
    assert "params" not in fetch.calls[0]
    assert fetch.calls[0]["timeout"] > 30


def test_cli_session_files_falls_back_to_the_harvested_listing_on_a_timeout():
    from cli.session_handoff import session_files

    listing = {"files": [{"path": "outputs/a.csv", "name": "a.csv", "size_bytes": 3}]}
    fetch = _ListingCalls([httpx.ReadTimeout("slow engine"), _Resp(200, listing)])
    assert [f["path"] for f in session_files("sess-1", fetch)] == ["outputs/a.csv"]
    assert "params" not in fetch.calls[0]
    assert fetch.calls[1]["params"] == {"live": "false"}


def test_cli_session_files_falls_back_when_the_client_wraps_the_timeout():
    from cli.client import AgnesTransportError
    from cli.session_handoff import session_files

    listing = {"files": [{"path": "outputs/a.csv", "name": "a.csv", "size_bytes": 3}]}
    wrapped = AgnesTransportError("Server didn't respond", hint="", logfile_path=None)
    wrapped.__cause__ = httpx.ReadTimeout("slow engine")
    fetch = _ListingCalls([wrapped, _Resp(200, listing)])
    assert [f["path"] for f in session_files("sess-1", fetch)] == ["outputs/a.csv"]
    assert fetch.calls[1]["params"] == {"live": "false"}


def test_cli_session_files_gives_no_files_when_the_listing_fails_for_another_reason():
    from cli.session_handoff import session_files

    fetch = _ListingCalls([httpx.ConnectError("refused")])
    assert session_files("sess-1", fetch) == []
    assert len(fetch.calls) == 1


def test_cli_session_files_gives_no_files_when_the_fallback_also_fails():
    from cli.session_handoff import session_files

    fetch = _ListingCalls([httpx.ReadTimeout("slow"), httpx.ReadTimeout("slower")])
    assert session_files("sess-1", fetch) == []
    assert len(fetch.calls) == 2


_UPLOADED = {"files": [{"path": "outputs/data.csv", "name": "data.csv", "size_bytes": 3}]}


@pytest.mark.parametrize("status", [502, 503, 504])
def test_cli_session_files_retries_with_live_false_on_an_engine_5xx(status):
    from cli.session_handoff import session_files

    fetch = _ListingCalls([_Resp(status, {}), _Resp(200, _UPLOADED)])
    assert [f["path"] for f in session_files("sess-1", fetch)] == ["outputs/data.csv"]
    assert "params" not in fetch.calls[0]
    assert fetch.calls[1]["params"] == {"live": "false"}


@pytest.mark.parametrize("status", [401, 403, 404, 500])
def test_cli_session_files_does_not_retry_on_other_statuses(status):
    from cli.session_handoff import session_files

    fetch = _ListingCalls([_Resp(status, {}), _Resp(200, _UPLOADED)])
    assert session_files("sess-1", fetch) == []
    assert len(fetch.calls) == 1


def _mcp_listing(monkeypatch, live_status):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        if request.url.params.get("live") == "false":
            return httpx.Response(200, json=_UPLOADED)
        return httpx.Response(live_status, json={})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        "app.api.mcp.foundation_tools.httpx.AsyncClient",
        lambda *a, **kw: real(transport=httpx.MockTransport(handler)),
    )
    return seen


@pytest.mark.parametrize("status", [502, 503, 504])
def test_mcp_session_files_retries_with_live_false_on_an_engine_5xx(monkeypatch, status):
    from app.api.mcp.foundation_tools import _session_files_for_ask

    seen = _mcp_listing(monkeypatch, status)
    result = asyncio.run(_session_files_for_ask("http://test", {}, "s1"))
    assert [f["path"] for f in result["files"]] == ["outputs/data.csv"]
    assert seen == [{}, {"live": "false"}]


@pytest.mark.parametrize("status", [403, 404])
def test_mcp_session_files_does_not_retry_on_other_statuses(monkeypatch, status):
    from app.api.mcp.foundation_tools import _session_files_for_ask

    seen = _mcp_listing(monkeypatch, status)
    assert asyncio.run(_session_files_for_ask("http://test", {}, "s1")) == {}
    assert seen == [{}]


def _stream_that_creates(target, payload: bytes):
    def stream(path, dest, /, *, overwrite=True, **params):
        target.write_bytes(b"from another process")
        if not overwrite and os.path.lexists(dest):
            raise FileExistsError(dest)
        with open(dest, "wb") as handle:
            handle.write(payload)
        return len(payload)

    return stream


def _invoke_file_with_stream(env, args, stream):
    from cli.main import app as cli_app
    from tests.test_agent_session_files import _cli_bridge

    get, post = _cli_bridge(env, env["owner_token"])
    with (
        patch("cli.commands.agent.api_get", get),
        patch("cli.commands.agent.api_post", post),
        patch("cli.commands.agent.api_get_stream", stream),
    ):
        return CliRunner().invoke(cli_app, args)


def test_cli_file_created_during_the_stream_is_not_replaced_without_force(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    out = tmp_path / "notes.csv"
    res = _invoke_file_with_stream(
        env,
        ["agent", "file", session_id, "outputs/notes.csv", "--out", str(out)],
        _stream_that_creates(out, b"downloaded"),
    )
    assert res.exit_code == 1
    assert out.read_bytes() == b"from another process"
    assert str(out) in res.stderr
    assert "--force" in res.stderr
    assert res.stdout == ""


def test_cli_file_created_during_the_stream_is_replaced_with_force(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    out = tmp_path / "notes.csv"
    res = _invoke_file_with_stream(
        env,
        ["agent", "file", session_id, "outputs/notes.csv", "--out", str(out), "--force"],
        _stream_that_creates(out, b"downloaded"),
    )
    assert res.exit_code == 0, res.output
    assert out.read_bytes() == b"downloaded"


def test_cli_file_refuses_a_dangling_symlink_without_force(env, tmp_path):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    out = tmp_path / "notes.csv"
    out.symlink_to(tmp_path / "nowhere")
    res = _run_cli(env, ["agent", "file", session_id, "outputs/notes.csv", "--out", str(out)])
    assert res.exit_code == 1
    assert out.is_symlink()
    assert not (tmp_path / "nowhere").exists()
    assert "--force" in res.stderr


def test_shared_link_still_refuses_an_outward_symlink_swapped_in_after_the_existence_check(env):
    from app.api import agent_runtime
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    _symlink_in_session(env, session_id, "outputs/swapped.bin", _owner_workspace_file(session_id))

    async def _check_passed_before_the_swap(*_args, **_kwargs):
        return True

    env["monkeypatch"].setattr(agent_runtime, "file_exists_for_chat", _check_passed_before_the_swap)
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/swapped.bin"
    )

    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")

    assert shared.status_code == 404
    assert b"private notes" not in shared.content


def test_shared_link_still_serves_a_regular_outputs_file(env):
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/deck.pptx"
    )

    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")

    assert shared.status_code == 200
    assert shared.content == LARGE_BYTES


def _swap_after_outputs_check(env, swap, *, on_call: int = 2):
    from app.api import chat_session_files

    real_check = chat_session_files._in_outputs_tree
    calls = {"n": 0}

    def check_then_swap(email, chat_id, resolved):
        verdict = real_check(email, chat_id, resolved)
        calls["n"] += 1
        if calls["n"] == on_call:
            swap()
        return verdict

    env["monkeypatch"].setattr(chat_session_files, "_in_outputs_tree", check_then_swap)
    return calls


def test_shared_link_refuses_a_file_swapped_for_an_outward_symlink_after_the_containment_check(env):
    from pathlib import Path

    from app.auth.agent_file_link import mint_file_link_token
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    deck = Path(session_dir_for(OWNER_EMAIL, session_id)) / "outputs" / "deck.pptx"
    outward = _owner_workspace_file(session_id)

    def swap():
        deck.unlink()
        deck.symlink_to(outward)

    _swap_after_outputs_check(env, swap)
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/deck.pptx"
    )

    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")

    assert shared.status_code == 404
    assert b"private notes" not in shared.content


def test_shared_link_refuses_a_directory_swapped_for_an_outward_symlink_after_the_containment_check(env):
    from pathlib import Path

    from app.auth.agent_file_link import mint_file_link_token
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    outputs = Path(session_dir_for(OWNER_EMAIL, session_id)) / "outputs"
    (outputs / "sub").mkdir()
    (outputs / "sub" / "report.bin").write_bytes(b"genuine report")
    outward_dir = Path(_owner_workspace_file(session_id, "report.bin")).parent

    def swap():
        (outputs / "sub").rename(outputs / "sub_real")
        (outputs / "sub").symlink_to(outward_dir)

    _swap_after_outputs_check(env, swap)
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/sub/report.bin"
    )

    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")

    assert shared.status_code == 404
    assert b"private notes" not in shared.content


def test_shared_link_serves_a_regular_outputs_file_with_its_length_and_attachment_headers(env):
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/deck.pptx"
    )

    shared = TestClient(env["app"]).get(f"/api/v1/files/shared/{token}")

    assert shared.status_code == 200
    assert shared.content == LARGE_BYTES
    assert shared.headers["content-length"] == str(len(LARGE_BYTES))
    assert shared.headers["content-disposition"].startswith("attachment")


def test_open_outputs_file_closes_the_descriptor_it_refuses(env):
    import os
    from pathlib import Path

    from app.api.chat_session_files import _open_outputs_file
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    outward = Path(_owner_workspace_file(session_id))
    before = len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else None

    refused = _open_outputs_file(OWNER_EMAIL, session_id, outward)

    assert refused is None
    if before is not None:
        assert len(os.listdir("/proc/self/fd")) == before
    assert session_dir_for(OWNER_EMAIL, session_id).exists()


def test_open_outputs_file_fails_closed_when_proc_fd_is_unavailable(env):
    from app.api.chat_session_files import _open_outputs_file

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]

    real_islink = os.path.islink
    env["monkeypatch"].setattr(
        os.path,
        "islink",
        lambda p: False if str(p).startswith("/proc/self/fd/") else real_islink(p),
    )

    from pathlib import Path

    from app.chat.workdir import session_dir_for

    deck = Path(session_dir_for(OWNER_EMAIL, session_id)) / "outputs" / "deck.pptx"
    assert _open_outputs_file(OWNER_EMAIL, session_id, deck) is None


def test_redact_secret_path_hides_only_the_shared_link_token():
    from app.logging_config import redact_secret_path

    assert redact_secret_path("/api/v1/files/shared/abc.def.ghi") == "/api/v1/files/shared/{token}"
    assert redact_secret_path("/api/v1/files/shared/abc.def.ghi?x=1") == "/api/v1/files/shared/{token}?x=1"
    assert redact_secret_path("/api/v1/sessions/s1/files") == "/api/v1/sessions/s1/files"
    assert redact_secret_path("/agnes/api/v1/files/shared/abc.def") == "/agnes/api/v1/files/shared/{token}"
    assert redact_secret_path("/x/api/v1/files/shared/abc?x=1") == "/x/api/v1/files/shared/{token}?x=1"


def test_access_log_filter_redacts_the_shared_link_token():
    import logging

    from app.logging_config import _OAuthCallbackQueryRedactFilter

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/api/v1/files/shared/secret.jwt.value", "1.1", 200),
        None,
    )

    _OAuthCallbackQueryRedactFilter().filter(record)

    assert "secret.jwt.value" not in record.getMessage()
    assert "/api/v1/files/shared/{token}" in record.getMessage()


def test_an_unexpected_error_on_the_shared_route_never_logs_the_token(env, caplog):
    import logging

    from app.api import agent_runtime
    from app.auth.agent_file_link import mint_file_link_token

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    token, _ = mint_file_link_token(
        user_id="owner1", email=OWNER_EMAIL, session_id=session_id, path="outputs/deck.pptx"
    )

    async def boom(*_args, **_kwargs):
        raise RuntimeError("engine exploded")

    env["monkeypatch"].setattr(agent_runtime, "_serve_session_file", boom)
    caplog.set_level(logging.ERROR)

    response = TestClient(env["app"], raise_server_exceptions=False).get(f"/api/v1/files/shared/{token}")

    assert response.status_code == 500
    assert token not in caplog.text
    assert "/api/v1/files/shared/{token}" in caplog.text
