from __future__ import annotations

import asyncio
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client import Client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

from tests.test_mcp_transport_auth_parity import _mint_pat


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def live_agnes(seeded_app_fresh):
    pat, _ = _mint_pat()
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(seeded_app_fresh["client"].app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", pat
    server.should_exit = True
    thread.join(10)


def _authorized(pat: str) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(headers={"Authorization": f"Bearer {pat}"}, timeout=httpx2.Timeout(30, read=60))


async def _over_handshake(read, write) -> tuple[str, set[str], bool]:
    async with ClientSession(read, write) as session:
        init = await session.initialize()
        tools = await session.list_tools()
        result = await session.call_tool("tool_docs", {"tool_name": "catalog"})
        return init.protocol_version, {t.name for t in tools.tools}, bool(result.is_error)


async def _streamable_handshake(base: str, pat: str) -> tuple[str, set[str], bool]:
    async with (
        _authorized(pat) as http,
        streamable_http_client(f"{base}/api/mcp/http", http_client=http) as (read, write),
    ):
        return await _over_handshake(read, write)


async def _streamable_discover(base: str, pat: str) -> tuple[str, set[str], bool]:
    async with (
        _authorized(pat) as http,
        Client(streamable_http_client(f"{base}/api/mcp/http", http_client=http)) as client,
    ):
        tools = await client.list_tools()
        result = await client.call_tool("tool_docs", {"tool_name": "catalog"})
        return client.protocol_version, {t.name for t in tools.tools}, bool(result.is_error)


async def _sse_handshake(base: str, pat: str) -> tuple[str, set[str], bool]:
    async with sse_client(f"{base}/api/mcp/sse", headers={"Authorization": f"Bearer {pat}"}) as (read, write):
        return await _over_handshake(read, write)


def test_every_hosted_transport_serves_the_foundation_tools_to_a_current_sdk_client(live_agnes):
    from app.api.mcp.foundation_tools import CHAT_SESSION_TOOL_NAMES, FOUNDATION_TOOL_NAMES

    base, pat = live_agnes
    outcomes = {
        "streamable+initialize": asyncio.run(_streamable_handshake(base, pat)),
        "streamable+discover": asyncio.run(_streamable_discover(base, pat)),
        "sse+initialize": asyncio.run(_sse_handshake(base, pat)),
    }
    for label, (protocol, names, is_error) in outcomes.items():
        assert {"catalog", "query", "tool_docs"} <= names, label
        assert len(names & set(FOUNDATION_TOOL_NAMES)) > 50, label
        assert is_error is False, label
        assert not (names & set(CHAT_SESSION_TOOL_NAMES)), label
    assert outcomes["streamable+initialize"][0] == "2025-11-25"
    assert outcomes["sse+initialize"][0] == "2025-11-25"
    assert outcomes["streamable+discover"][0] == "2026-07-28"


def test_the_streamable_transport_still_asks_an_anonymous_caller_to_authenticate(live_agnes):
    base, _ = live_agnes
    response = httpx2.post(
        f"{base}/api/mcp/http",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert response.status_code == 401
    assert "resource_metadata=" in response.headers["www-authenticate"]
