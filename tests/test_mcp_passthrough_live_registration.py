from __future__ import annotations

import asyncio
import socket
import threading
import time
import uuid
from unittest.mock import AsyncMock, patch

import httpx2
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client import Client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

from connectors.mcp.client import ToolCallResult
from src.repositories import mcp_sources_repo, tool_registry_repo, user_group_members_repo, user_groups_repo
from src.repositories.tool_registry import PASSTHROUGH
from tests.test_mcp_transport_auth_parity import _mint_pat

TRANSPORTS = ["streamable", "discover", "sse"]
SCHEMA = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}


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


def _register(*, granted: bool = True, schema=SCHEMA, mutating: bool = False) -> dict:
    tag = uuid.uuid4().hex[:8]
    source_id = f"live_{tag}"
    tool_id = f"live-{tag}.run"
    mcp_sources_repo().upsert(id=source_id, name=f"live-{tag}", transport="stdio", command="/bin/true", args=[])
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="run",
        exposed_name=f"live_run_{tag}",
        mode=PASSTHROUGH,
        description="registered after the server started",
        input_schema=schema,
        mutating=mutating,
    )
    if granted:
        group = user_groups_repo().create(name=f"live-grp-{tag}", description=None)
        user_group_members_repo().add_member("analyst1", group["id"], source="admin")
        tool_registry_repo().add_grant(tool_id, group["id"])
    return {"tag": tag, "source_id": source_id, "tool_id": tool_id, "name": f"live_run_{tag}"}


async def _with_client(kind: str, base: str, pat: str, work):
    headers = {"Authorization": f"Bearer {pat}"}
    if kind == "sse":
        async with (
            sse_client(f"{base}/api/mcp/sse", headers=headers) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            return await work(session)
    http = httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30, read=60))
    async with http:
        url = f"{base}/api/mcp/http/"
        if kind == "discover":
            async with Client(streamable_http_client(url, http_client=http)) as client:
                return await work(client)
        async with (
            streamable_http_client(url, http_client=http) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            return await work(session)


async def _call(client, name: str, arguments: dict) -> tuple[bool, str]:
    try:
        result = await client.call_tool(name, arguments)
    except Exception as exc:  # noqa: BLE001
        return True, str(exc)
    return bool(result.is_error), "".join(getattr(block, "text", "") for block in result.content)


def _run(kind, base, pat, work):
    return asyncio.run(_with_client(kind, base, pat, work))


def _upstream(text: str = "upstream says hi"):
    return patch(
        "app.api.mcp.tools_generator.call_tool_async",
        new=AsyncMock(return_value=ToolCallResult(text=text, data=None, is_error=False)),
    )


def _tool_call_audits(log_safe) -> list[dict]:
    return [call.kwargs for call in log_safe.call_args_list if call.kwargs.get("action") == "mcp.tool_call"]


@pytest.mark.parametrize("kind", TRANSPORTS)
def test_a_tool_registered_after_the_server_started_is_listed_for_its_grantee(live_agnes, kind):
    base, pat = live_agnes
    seed = _register()

    async def work(client):
        return {tool.name: tool for tool in (await client.list_tools()).tools}

    tools = _run(kind, base, pat, work)

    assert seed["name"] in tools
    assert tools[seed["name"]].input_schema == SCHEMA
    assert tools[seed["name"]].annotations.read_only_hint is True


@pytest.mark.parametrize("kind", TRANSPORTS)
def test_a_tool_registered_after_the_server_started_is_callable_and_audited(live_agnes, kind):
    base, pat = live_agnes
    seed = _register()

    async def work(client):
        return await _call(client, seed["name"], {"q": "x"})

    with _upstream("upstream says hi") as upstream, patch("src.audit_helpers.log_safe") as log_safe:
        is_error, text = _run(kind, base, pat, work)

    assert (is_error, text) == (False, "upstream says hi")
    upstream.assert_awaited_once()
    assert upstream.await_args.args[1] == "run"
    assert upstream.await_args.kwargs["arguments"] == {"q": "x"}
    assert upstream.await_args.kwargs["caller_user_id"] == "analyst1"
    audits = [a for a in _tool_call_audits(log_safe) if a["resource"] == f"mcp_tool:{seed['name']}"]
    assert [(a["user_id"], a["result"]) for a in audits] == [("analyst1", "success")]


@pytest.mark.parametrize("kind", TRANSPORTS)
def test_an_ungranted_tool_is_neither_listed_nor_callable_and_the_refusal_is_audited(live_agnes, kind):
    base, pat = live_agnes
    seed = _register(granted=False)

    async def work(client):
        listed = {tool.name for tool in (await client.list_tools()).tools}
        return listed, await _call(client, seed["name"], {"q": "x"})

    with _upstream() as upstream, patch("src.audit_helpers.log_safe") as log_safe:
        listed, (is_error, text) = _run(kind, base, pat, work)

    assert seed["name"] not in listed
    assert is_error is True
    assert "no grant" in text
    upstream.assert_not_awaited()
    audits = [a for a in _tool_call_audits(log_safe) if a["resource"] == f"mcp_tool:{seed['name']}"]
    assert [a["result"] for a in audits] == ["error:ToolError"]


@pytest.mark.parametrize("kind", TRANSPORTS)
def test_an_edit_made_while_the_server_runs_reaches_the_next_request(live_agnes, kind):
    base, pat = live_agnes
    seed = _register()
    changed = {"type": "object", "properties": {"limit": {"type": "integer"}}}

    async def listed_schema(client):
        return {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}[seed["name"]]

    assert _run(kind, base, pat, listed_schema) == SCHEMA
    tool_registry_repo().upsert(
        tool_id=seed["tool_id"],
        source_id=seed["source_id"],
        original_name="run",
        exposed_name=seed["name"],
        mode=PASSTHROUGH,
        description="edited",
        input_schema=changed,
    )
    assert _run(kind, base, pat, listed_schema) == changed
