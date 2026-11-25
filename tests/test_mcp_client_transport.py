"""Unit tests for connectors/mcp/client.py transport routing + auth headers.

Mocks the SDK's three transport constructors so the tests run without a
network connection or a subprocess. Covers:

* HTTP (Streamable) and SSE branches dispatch to the right SDK function.
* ``url`` is passed through verbatim.
* ``_build_http_headers`` builds the correct ``Authorization`` header for
  bearer / basic / none / missing-env-var.
* Unsupported transport raises ``NotImplementedError`` with a clear message.
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from connectors.mcp import client as mcp_client

# ── _build_http_headers ────────────────────────────────────────────────────


def test_build_headers_none_method_returns_empty():
    assert mcp_client._build_http_headers({"auth_method": "none"}) == {}
    assert mcp_client._build_http_headers({"auth_method": ""}) == {}
    assert mcp_client._build_http_headers({}) == {}


def test_build_headers_bearer(monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "secret-abc")
    src = {"auth_method": "bearer", "auth_secret_env": "MY_TOKEN"}
    assert mcp_client._build_http_headers(src) == {"Authorization": "Bearer secret-abc"}


def test_build_headers_basic_encodes_userpass(monkeypatch):
    monkeypatch.setenv("MY_CRED", "alice:wonderland")
    src = {"auth_method": "basic", "auth_secret_env": "MY_CRED"}
    expected = "Basic " + base64.b64encode(b"alice:wonderland").decode()
    assert mcp_client._build_http_headers(src) == {"Authorization": expected}


def test_build_headers_missing_env_falls_through_to_anon(monkeypatch):
    monkeypatch.delenv("MY_TOKEN", raising=False)
    src = {"auth_method": "bearer", "auth_secret_env": "MY_TOKEN"}
    # No exception, no Authorization header — caller will attempt anonymous.
    assert mcp_client._build_http_headers(src) == {}


# ── _open_session transport routing ────────────────────────────────────────


def _fake_streams_cm(streams):
    """Build an async context manager that yields a fixed tuple of streams."""

    @asynccontextmanager
    async def cm(*args, **kwargs):
        cm.last_call = (args, kwargs)
        yield streams

    cm.last_call = None
    return cm


def _fake_client_session():
    """ClientSession() replacement: async-context, .initialize() awaited."""
    session = MagicMock(name="ClientSession")
    session.initialize = AsyncMock()
    session_cm = MagicMock(name="ClientSession.cm")
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=False)
    ctor = MagicMock(return_value=session_cm)
    return ctor, session


def test_http_transport_dispatches_to_streamable_client(monkeypatch):
    streams = (MagicMock(name="read"), MagicMock(name="write"))
    fake_http = _fake_streams_cm(streams)
    fake_sse = _fake_streams_cm(("r", "w"))
    ctor, _session = _fake_client_session()

    monkeypatch.setattr(mcp_client, "streamable_http_client", fake_http)
    monkeypatch.setattr(mcp_client, "sse_client", fake_sse)
    monkeypatch.setattr(mcp_client, "BoundedClientSession", ctor)

    src = {
        "transport": "http",
        "url": "https://upstream.example.com/mcp",
        "auth_method": "bearer",
        "auth_secret_env": "MY_TOKEN",
    }
    monkeypatch.setenv("MY_TOKEN", "x")

    async def _drive():
        async with mcp_client._open_session(src):
            pass

    asyncio.run(_drive())

    assert fake_http.last_call is not None, "streamable client should have been entered"
    assert fake_sse.last_call is None, "sse client should NOT have been entered for http transport"
    args, kwargs = fake_http.last_call
    assert args[0] == "https://upstream.example.com/mcp"
    assert kwargs["http_client"].headers["Authorization"] == "Bearer x"
    assert kwargs["max_sse_event_size"] is None


def test_sse_transport_dispatches_to_sse_client(monkeypatch):
    streams = (MagicMock(name="read"), MagicMock(name="write"))
    fake_http = _fake_streams_cm((MagicMock(), MagicMock()))
    fake_sse = _fake_streams_cm(streams)
    ctor, _session = _fake_client_session()

    monkeypatch.setattr(mcp_client, "streamable_http_client", fake_http)
    monkeypatch.setattr(mcp_client, "sse_client", fake_sse)
    monkeypatch.setattr(mcp_client, "BoundedClientSession", ctor)

    src = {"transport": "sse", "url": "https://legacy.example/mcp/sse"}

    async def _drive():
        async with mcp_client._open_session(src):
            pass

    asyncio.run(_drive())

    assert fake_sse.last_call is not None
    assert fake_http.last_call is None
    args, kwargs = fake_sse.last_call
    assert args[0] == "https://legacy.example/mcp/sse"
    # No auth → headers=None (keeps the SDK's default User-Agent path)
    assert kwargs["headers"] is None


def test_http_transport_without_url_raises_value_error():
    src = {"transport": "http"}

    async def _drive():
        async with mcp_client._open_session(src):
            pass  # pragma: no cover

    with pytest.raises(ValueError, match="'url'"):
        asyncio.run(_drive())


async def _close_pool():
    from connectors.mcp import session_pool

    await session_pool.close_all()


def _patch_stdio_everywhere(monkeypatch, params_factory, streams_cm, session_ctor):
    """Patch the stdio transport on BOTH paths that can launch it.

    Since the session pool landed, a stdio source is served from a warm
    process by default and the direct spawn is the fallback. The params are
    built before that fork, so these tests parametrize over both: what gets
    launched must not depend on which path launched it.
    """
    from connectors.mcp import session_pool

    monkeypatch.setattr(mcp_client, "StdioServerParameters", params_factory)
    monkeypatch.setattr(mcp_client, "stdio_client", streams_cm)
    monkeypatch.setattr(mcp_client, "BoundedClientSession", session_ctor)
    monkeypatch.setattr(session_pool, "stdio_client", streams_cm)
    monkeypatch.setattr(session_pool, "BoundedClientSession", session_ctor)
    monkeypatch.setattr(session_pool, "spec_key", lambda params, **kw: "test-key")


@pytest.mark.parametrize("pooled", (True, False))
def test_stdio_env_is_base_secret_overlays(monkeypatch, pooled):
    """Per-source ``env`` is the base; the auth_secret_env secret overlays it."""
    captured = {}

    def _fake_stdio_params(*, command, args, env):
        captured["command"] = command
        captured["args"] = args
        captured["env"] = env
        return MagicMock(name="StdioServerParameters")

    fake_stdio = _fake_streams_cm((MagicMock(name="read"), MagicMock(name="write")))
    ctor, _session = _fake_client_session()

    monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "1" if pooled else "0")
    _patch_stdio_everywhere(monkeypatch, _fake_stdio_params, fake_stdio, ctor)
    monkeypatch.setattr(mcp_client, "_lookup_secret_for_source", lambda src, **kw: "tok-123")

    src = {
        "transport": "stdio",
        "command": "crm-mcp",
        "args": ["--flag"],
        "env": {"CRM_API_URL": "u"},
        "auth_secret_env": "CRM_TOKEN",
    }

    async def _drive():
        async with mcp_client._open_session(src):
            pass

    asyncio.run(_drive())
    asyncio.run(_close_pool())

    assert captured["command"] == "crm-mcp"
    assert captured["args"] == ["--flag"]
    # base env preserved, secret overlaid under its env-var name
    assert captured["env"] == {"CRM_API_URL": "u", "CRM_TOKEN": "tok-123"}


@pytest.mark.parametrize("pooled", (True, False))
def test_stdio_no_env_no_secret_passes_none(monkeypatch, pooled):
    """No env and no secret → env=None (prior behavior, unchanged)."""
    captured = {}

    def _fake_stdio_params(*, command, args, env):
        captured["env"] = env
        return MagicMock(name="StdioServerParameters")

    fake_stdio = _fake_streams_cm((MagicMock(name="read"), MagicMock(name="write")))
    ctor, _session = _fake_client_session()

    monkeypatch.setenv("AGNES_MCP_SESSION_POOL", "1" if pooled else "0")
    _patch_stdio_everywhere(monkeypatch, _fake_stdio_params, fake_stdio, ctor)

    src = {"transport": "stdio", "command": "plain-mcp"}

    async def _drive():
        async with mcp_client._open_session(src):
            pass

    asyncio.run(_drive())
    asyncio.run(_close_pool())

    assert captured["env"] is None


def test_unknown_transport_raises_notimplemented():
    src = {"transport": "websocket", "url": "wss://x"}

    async def _drive():
        async with mcp_client._open_session(src):
            pass  # pragma: no cover

    with pytest.raises(NotImplementedError, match="websocket"):
        asyncio.run(_drive())


# ── per-user pool-key salting ──────────────────────────────────────────────


class _RecordingPool:
    """Stands in for the session pool; records the key_salt of every acquire."""

    def __init__(self) -> None:
        self.salts: list = []

    @asynccontextmanager
    async def acquire(self, params, *, key_salt=""):
        self.salts.append(key_salt)
        yield MagicMock(name="pooled-session")


@pytest.mark.parametrize(
    "scope,caller,expected",
    [
        ("per_user", "alice", "user:alice"),
        ("per_user", "bob", "user:bob"),
        ("per_user", None, ""),  # caller-less materialize: one identity, unsalted
        ("shared", "alice", ""),
        (None, "alice", ""),  # scope defaults to shared
    ],
)
def test_stdio_pool_key_is_salted_with_the_user_for_per_user_sources(monkeypatch, scope, caller, expected):
    """A `scope='per_user'` source must never share a warm subprocess between
    two users, even when their resolved credentials coincide (no stored
    secret, or an identical value): the upstream process can retain
    per-session state. `_open_session` is the one seam that knows both the
    scope and the caller, so it salts the pool key there."""
    from connectors.mcp import session_pool

    pool = _RecordingPool()
    monkeypatch.setattr(session_pool, "pool_enabled", lambda: True)
    monkeypatch.setattr(session_pool, "get_pool", lambda: pool)

    src = {"transport": "stdio", "command": "crm-mcp"}
    if scope is not None:
        src["scope"] = scope

    async def _drive():
        async with mcp_client._open_session(src, caller_user_id=caller):
            pass

    asyncio.run(_drive())
    assert pool.salts == [expected]


def test_installed_mcp_sdk_still_speaks_the_api_this_repo_calls():
    import importlib
    import inspect

    importlib.import_module("mcp.server.mcpserver")

    from connectors.mcp import client as mcp_client

    params = inspect.signature(mcp_client.streamable_http_client).parameters
    assert "url" in params
    assert "http_client" in params
    assert "max_sse_event_size" in params


def test_the_mcp_install_hint_carries_the_same_bound_as_pyproject():
    """`agnes mcp` catches the FastMCP ImportError and tells the reader what to
    install. That hint has to carry pyproject's bound, or it resolves the very
    SDK whose missing module raised the error being reported — sending the
    reader straight back to the same message.

    Pinned against pyproject rather than a literal so the two cannot drift:
    they did, the moment the cap was added.
    """
    import pathlib
    import re
    import tomllib

    root = pathlib.Path(__file__).resolve().parents[1]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text())
    spec = next(d for d in pyproject["project"]["dependencies"] if re.match(r"^mcp\b", d))

    hint = (root / "cli" / "commands" / "mcp.py").read_text()
    assert f"uv pip install '{spec}'" in hint, (
        f"the install hint in cli/commands/mcp.py must offer {spec!r} -- "
        "pyproject's bound is what makes the resulting install usable"
    )


RUN_TOKEN = "run-token-value-0123456789"


@pytest.fixture
def stub_methods(monkeypatch, tmp_path):
    import io
    import json

    from src import mcp_source_health
    from tests import _mcp_status_stub

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(mcp_source_health, "_status_repo", lambda: None)
    serve = _mcp_status_stub._Handler.do_POST
    seen: dict = {"methods": [], "fail_next_call": False}

    def recording_post(handler):
        body = handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
        method = json.loads(body or b"{}").get("method")
        seen["methods"].append(method)
        if method == "tools/call" and seen["fail_next_call"]:
            seen["fail_next_call"] = False
            handler.path = "/rpcerror"
        connection = handler.rfile
        handler.rfile = io.BytesIO(body)
        try:
            serve(handler)
        finally:
            handler.rfile = connection

    monkeypatch.setattr(_mcp_status_stub._Handler, "do_POST", recording_post)
    return seen


def _run_source(base: str) -> dict:
    return {
        "id": "src_run",
        "name": "run",
        "transport": "http",
        "url": f"{base}/ok",
        "auth_method": "bearer",
        "auth_secret_env": "RUN_SESSION_TOKEN",
    }


def test_a_run_reuses_one_http_session_until_the_credential_changes(monkeypatch, stub_methods):
    from connectors.mcp.run_sessions import RunSessions
    from tests._mcp_status_stub import stub_server

    monkeypatch.setenv("RUN_SESSION_TOKEN", RUN_TOKEN)

    async def scenario(source):
        sessions = RunSessions()
        try:
            for _ in range(3):
                await mcp_client.call_tool_async(source, "probe", {}, sessions=sessions)
            monkeypatch.setenv("RUN_SESSION_TOKEN", RUN_TOKEN + "-rotated")
            await mcp_client.call_tool_async(source, "probe", {}, sessions=sessions)
        finally:
            await sessions.aclose()
        leftover = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        return sessions.opened, leftover

    with stub_server() as base:
        opened, leftover = asyncio.run(scenario(_run_source(base)))
    assert opened == 2 and leftover == []
    assert stub_methods["methods"].count("initialize") == 2
    assert stub_methods["methods"].count("tools/call") == 4


def test_a_call_failing_on_a_reused_session_drops_it_and_still_scrubs_the_credential(monkeypatch, stub_methods):
    from mcp.shared.exceptions import MCPError

    from connectors.mcp.run_sessions import RunSessions
    from tests._mcp_status_stub import stub_server

    monkeypatch.setenv("RUN_SESSION_TOKEN", RUN_TOKEN)

    async def scenario(source):
        sessions = RunSessions()
        try:
            await mcp_client.call_tool_async(source, "probe", {}, sessions=sessions)
            stub_methods["fail_next_call"] = True
            with pytest.raises(MCPError) as failed:
                await mcp_client.call_tool_async(source, "probe", {}, sessions=sessions)
            await mcp_client.call_tool_async(source, "probe", {}, sessions=sessions)
        finally:
            await sessions.aclose()
        return sessions.opened, failed.value

    with stub_server() as base:
        opened, exc = asyncio.run(scenario(_run_source(base)))
    assert opened == 2
    assert stub_methods["methods"].count("initialize") == 2
    assert RUN_TOKEN not in (exc.mcp_diagnosis.message or "")


def test_parallel_calls_open_their_own_sessions_at_the_same_time():
    from contextlib import asynccontextmanager

    from connectors.mcp.run_sessions import RunSessions

    async def scenario():
        sessions = RunSessions()
        opening = {"now": 0}
        both = asyncio.Event()

        @asynccontextmanager
        async def opener(relay):
            opening["now"] += 1
            if opening["now"] == 2:
                both.set()
            await asyncio.wait_for(both.wait(), timeout=5)
            yield object()

        async def call():
            async with sessions.checkout("slot", "cred", opener, object()) as session:
                return session

        try:
            first, second = await asyncio.gather(call(), call())
        finally:
            await sessions.aclose()
        return sessions.opened, first is not second

    assert asyncio.run(scenario()) == (2, True)
