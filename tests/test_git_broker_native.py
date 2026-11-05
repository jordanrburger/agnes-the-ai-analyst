"""Native-runner half of the git broker (§D): relay ``/git`` leg, runner env,
manager ticket minting, and the in-sandbox egress hook.

The broker route itself is ``tests/test_broker_git.py``.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.chat.relay import Relay

# ── relay ───────────────────────────────────────────────────────────────────


def test_git_prefix_rides_its_own_ticket():
    r = Relay(server_url="http://agnes:8000")
    r.set_tickets(main="M", mcp="C", data_apps="D", git="G")
    assert r._ticket_for_path("/git/github.com/acme/app/info/refs") == "G"
    # `/data-apps.git` is a different prefix and keeps its own scope.
    assert r._ticket_for_path("/data-apps.git/slug/info/refs") == "D"


def test_git_ticket_defaults_to_none_and_is_memory_only():
    r = Relay(server_url="http://agnes:8000")
    r.set_tickets(main="M", mcp="C", data_apps="D")
    assert not r._ticket_for_path("/git/github.com/acme/app/info/refs")
    r.set_tickets(main="M", mcp="C", git="GITTOK")
    assert "GITTOK" not in os.environ.values()


def _serve_relay_against(handler):
    """Start a relay whose outbound client is an httpx MockTransport."""
    r = Relay(server_url="http://agnes:8000")
    r.set_tickets(main="M", mcp="C", data_apps="D", git="GITTICKET")
    return r


async def _raw_request(port: int, raw: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(raw)
    await writer.drain()
    data = b""
    while True:
        chunk = await asyncio.wait_for(reader.read(65536), timeout=5)
        if not chunk:
            break
        data += chunk
        if data.endswith(b"0\r\n\r\n"):
            break
    writer.close()
    return data


def _dechunk(body: bytes) -> bytes:
    out = b""
    while body:
        size_line, _, rest = body.partition(b"\r\n")
        size = int(size_line, 16)
        if size == 0:
            break
        out += rest[:size]
        body = rest[size + 2 :]
    return out


def test_git_leg_streams_a_chunked_push_and_its_response():
    seen: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = await request.aread()
        return httpx.Response(200, headers={"content-type": "application/x-git-receive-pack-result"}, content=b"RESULT")

    async def _run() -> bytes:
        r = _serve_relay_against(handler)
        port = await r.start()
        await r._client.aclose()
        r._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            raw = (
                b"POST /git/github.com/acme/app/git-receive-pack HTTP/1.1\r\n"
                b"Host: x\r\nContent-Type: application/x-git-receive-pack-request\r\n"
                b"Authorization: Basic c2FuZGJveDpub3BlCg==\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
                b"4\r\nPACK\r\n5\r\n-DATA\r\n0\r\n\r\n"
            )
            return await _raw_request(port, raw)
        finally:
            await r.stop()

    data = asyncio.run(_run())
    head, _, body = data.partition(b"\r\n\r\n")
    assert b"HTTP/1.1 200" in head
    assert b"Transfer-Encoding: chunked" in head
    assert b"Content-Type: application/x-git-receive-pack-result" in head
    assert _dechunk(body) == b"RESULT"
    assert seen["method"] == "POST"
    assert seen["url"] == "http://agnes:8000/api/broker/git/github.com/acme/app/git-receive-pack"
    assert seen["auth"] == "Bearer GITTICKET"  # the caller's own credential was replaced
    assert seen["body"] == b"PACK-DATA"


def test_git_leg_passes_get_and_query_through():
    seen: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        return httpx.Response(200, headers={"content-type": "text/plain"}, content=b"refs")

    async def _run() -> bytes:
        r = _serve_relay_against(handler)
        port = await r.start()
        await r._client.aclose()
        r._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            raw = b"GET /git/github.com/acme/app/info/refs?service=git-upload-pack HTTP/1.1\r\nHost: x\r\n\r\n"
            return await _raw_request(port, raw)
        finally:
            await r.stop()

    data = asyncio.run(_run())
    assert _dechunk(data.partition(b"\r\n\r\n")[2]) == b"refs"
    assert seen["method"] == "GET"
    assert seen["url"].endswith("/api/broker/git/github.com/acme/app/info/refs?service=git-upload-pack")


def test_git_leg_reports_an_unreachable_broker_as_502():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    async def _run() -> bytes:
        r = _serve_relay_against(handler)
        port = await r.start()
        await r._client.aclose()
        r._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /git/github.com/acme/app/info/refs HTTP/1.1\r\nHost: x\r\n\r\n")
            await writer.drain()
            data = await asyncio.wait_for(reader.read(4096), timeout=5)
            writer.close()
            return data
        finally:
            await r.stop()

    assert b"502" in asyncio.run(_run())


def test_git_leg_without_a_ticket_fails_closed():
    async def _run() -> bytes:
        r = Relay(server_url="http://agnes:8000")
        r.set_tickets(main="M", mcp="C")  # no git ticket
        port = await r.start()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"GET /git/github.com/acme/app/info/refs HTTP/1.1\r\nHost: x\r\n\r\n")
            await writer.drain()
            data = await asyncio.wait_for(reader.read(4096), timeout=5)
            writer.close()
            return data
        finally:
            await r.stop()

    assert b"503" in asyncio.run(_run())


# ── runner env ──────────────────────────────────────────────────────────────


class _FakeRelay:
    def __init__(self, server_url=""):
        self.server_url = server_url

    async def start(self):
        return 45678


def _start_relay_env(monkeypatch, extra: dict) -> dict:
    from app.chat import relay as relay_mod
    from app.chat import runner

    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_CONFIG_", "AGNES_GIT"))}
    env.update(extra)
    monkeypatch.setattr(os, "environ", env)
    monkeypatch.setattr(relay_mod, "Relay", _FakeRelay)
    monkeypatch.setattr(runner, "_relay", None)
    asyncio.run(runner._start_relay())
    return env


def test_runner_sets_git_rewrite_when_the_broker_is_on(monkeypatch):
    env = _start_relay_env(monkeypatch, {"AGNES_GIT_BROKER": "1"})
    assert env["AGNES_GIT_BASE"] == "http://127.0.0.1:45678/git"
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "url.http://127.0.0.1:45678/git/github.com/.insteadOf"
    assert env["GIT_CONFIG_VALUE_0"] == "https://github.com/"
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_runner_extends_an_existing_git_config_count(monkeypatch):
    env = _start_relay_env(
        monkeypatch,
        {"AGNES_GIT_BROKER": "1", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "c"},
    )
    assert env["GIT_CONFIG_COUNT"] == "2"
    assert env["GIT_CONFIG_KEY_0"] == "a.b"
    assert env["GIT_CONFIG_KEY_1"].endswith("/git/github.com/.insteadOf")


def test_runner_sets_no_git_env_without_the_broker(monkeypatch):
    env = _start_relay_env(monkeypatch, {})
    assert "AGNES_GIT_BASE" not in env
    assert "GIT_CONFIG_COUNT" not in env


def test_ticket_push_frame_forwards_the_git_ticket(monkeypatch):
    from app.chat import runner

    relay = MagicMock()
    monkeypatch.setattr(runner, "_relay", relay)
    queue: asyncio.Queue = asyncio.Queue()
    asyncio.run(runner._dispatch_frame({"type": "ticket_push", "main": "M", "mcp": "C", "git": "G"}, queue))
    relay.set_tickets.assert_called_once_with("M", "C", "", git="G")
    assert queue.empty()


# ── manager ─────────────────────────────────────────────────────────────────


class _Tickets:
    def __init__(self):
        self.minted: list[str] = []

    def mint(self, session_id, scope, ttl_seconds=3600):
        self.minted.append(scope)
        return f"tok-{scope}"


def _push_frame(monkeypatch, *, agent_id, git_hosts) -> tuple[dict, list[str]]:
    import app.chat.manager as manager_mod
    import src.agent_credentials as creds_mod
    from app.chat.config import ChatConfig
    from app.chat.types import RELAY_PROTOCOL_VERSION, SessionState

    tickets = _Tickets()
    monkeypatch.setattr(manager_mod, "ticket_repo", lambda: tickets)
    monkeypatch.setattr(creds_mod, "agent_git_hosts", lambda aid: git_hosts if aid == "ag_1" else [])
    written: list[bytes] = []
    stdin = SimpleNamespace(write=written.append, drain=_anoop)
    live = manager_mod.LiveSession(
        chat_id="c1",
        user_email="owner@example.com",
        state=SessionState.ACTIVE,
        agent_id=agent_id,
        handle=SimpleNamespace(stdin=stdin),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
    )
    manager = manager_mod.ChatManager(
        provider=SimpleNamespace(provides_own_credentials=False),
        workdir_mgr=MagicMock(),
        repo=SimpleNamespace(
            get_session=lambda cid: SimpleNamespace(agent_id=agent_id, relay_protocol_version=RELAY_PROTOCOL_VERSION)
        ),
        config=ChatConfig(),
    )
    asyncio.run(manager._push_ticket_frame(live))
    return json.loads(written[0]), tickets.minted


async def _anoop():
    return None


def test_manager_mints_git_ticket_for_an_agent_with_a_git_credential(monkeypatch):
    frame, minted = _push_frame(monkeypatch, agent_id="ag_1", git_hosts=["github.com"])
    assert frame["git"] == "tok-git"
    assert "git" in minted


@pytest.mark.parametrize(("agent_id", "hosts"), [("ag_1", []), (None, ["github.com"]), ("ag_other", [])])
def test_manager_mints_no_git_ticket_otherwise(monkeypatch, agent_id, hosts):
    frame, minted = _push_frame(monkeypatch, agent_id=agent_id, git_hosts=hosts)
    assert "git" not in frame
    assert "git" not in minted
    assert {"main", "mcp", "data_apps"} <= set(minted)


def test_agent_git_hosts_is_tolerant(monkeypatch):
    import src.repositories as repos
    from src.agent_credentials import agent_git_hosts
    from src.repositories import RequiresPostgresBackend

    def _raise():
        raise RequiresPostgresBackend("agent_credentials")

    monkeypatch.setattr(repos, "agent_credentials_repo", _raise)
    assert agent_git_hosts("ag_1") == []
    monkeypatch.setattr(
        repos,
        "agent_credentials_repo",
        lambda: SimpleNamespace(
            list_for_agent=lambda aid: [
                {"kind": "git", "ref": "github.com"},
                {"kind": "git", "ref": "evil.example"},
                {"kind": "mcp_source", "ref": "src_1"},
            ]
        ),
    )
    assert agent_git_hosts("ag_1") == ["github.com"]
    assert agent_git_hosts(None) == []


# ── egress hook ─────────────────────────────────────────────────────────────

HOOK = Path("app/initial_workspace_default/.claude/hooks/pre_tool_use.py")


def _load_hook(monkeypatch, env: dict):
    for k in [k for k in os.environ if k.startswith(("GIT_CONFIG_", "AGNES_GIT"))]:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("bundled_hook_git", HOOK)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hook_admits_rewritten_git_hosts(monkeypatch):
    base = "http://127.0.0.1:45678/git"
    mod = _load_hook(
        monkeypatch,
        {
            "AGNES_GIT_BASE": base,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": f"url.{base}/github.com/.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/",
        },
    )
    assert "github.com" in mod.ALLOWED_HOSTS


def test_hook_keeps_github_out_without_the_rewrite(monkeypatch):
    mod = _load_hook(monkeypatch, {})
    assert "github.com" not in mod.ALLOWED_HOSTS
