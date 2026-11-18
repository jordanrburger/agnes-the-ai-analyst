import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from app.api.mcp.tools_generator import EdgeToolNotAllowed, install_passthrough, install_tool_call_audit
from app.auth import mcp_edge_identity as edge
from src.repositories import audit_repo

USER = "edge-profile-user"


def _params(row):
    value = row["params"]
    return json.loads(value) if isinstance(value, str) else value


def _build():
    mcp = MCPServer("edge-profile", instructions="t")

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def read_thing() -> str:
        return "ok"

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=False))
    async def write_thing() -> str:
        return "wrote"

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def read_unlisted() -> str:
        return "ok"

    listing = install_passthrough(mcp, caller_id_fn=lambda: USER)
    install_tool_call_audit(mcp, caller_id_fn=lambda: USER)
    return mcp, listing


def _as_client(client_id):
    token = AccessToken(token="t", client_id=client_id, scopes=[], expires_at=None)
    return auth_context_var.set(AuthenticatedUser(token))


def _context():
    scope = {"state": {edge.STATE_KEY: edge.EdgeIdentity("sub-1", "a@example.com", USER, "ray-9", "203.0.113.9")}}
    request = SimpleNamespace(scope=scope, headers={})
    return SimpleNamespace(request_context=SimpleNamespace(request=request), transport=None)


@pytest.fixture
def edge_config(monkeypatch):
    cfg = edge.EdgeIdentityConfig(
        header="h",
        request_id_header="r",
        jwks_url="u",
        issuer="i",
        audience="a",
        allowed_email_domains=("example.com",),
        tool_allowlist=("read_thing", "write_thing"),
    )
    monkeypatch.setattr(edge, "load", lambda: cfg)


@pytest.fixture(autouse=True)
def _restricted_profile(monkeypatch):
    monkeypatch.setattr(edge, "full_tools", lambda: False)


def _rows():
    rows, _ = audit_repo().query(action="mcp.tool_call", user_id=USER, limit=20)
    return rows


def test_edge_listing_holds_only_read_only_allowlisted_tools(seeded_app, edge_config):
    _mcp, listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        assert [t.name for t in asyncio.run(listing())] == ["read_thing"]
    finally:
        auth_context_var.reset(reset)


def test_edge_refused_write_and_audited_read(seeded_app, edge_config):
    mcp, _ = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        for name in ("write_thing", "read_unlisted", "no_such_tool"):
            with pytest.raises(EdgeToolNotAllowed):
                asyncio.run(mcp.call_tool(name, {}, _context()))
        asyncio.run(mcp.call_tool("read_thing", {}, _context()))
    finally:
        auth_context_var.reset(reset)
    rows = _rows()
    assert len(rows) == 4
    refused = [r for r in rows if r["result"] == "error:tool_not_allowed"]
    assert {r["resource"] for r in refused} == {
        "mcp_tool:write_thing",
        "mcp_tool:read_unlisted",
        "mcp_tool:no_such_tool",
    }
    ok = next(r for r in rows if r["resource"] == "mcp_tool:read_thing")
    assert ok["result"] == "success"
    params = _params(ok)
    assert params["edge_subject"] == "sub-1"
    assert params["edge_request_id"] == "ray-9"
    assert params["client"] == "edge"
    assert params["edge_client_ip"] == "203.0.113.9"
    assert set(params) == {"tool", "args_hash", "client", "edge_subject", "edge_request_id", "edge_client_ip"}


def test_full_tools_serves_listed_write_tools(seeded_app, edge_config, monkeypatch):
    monkeypatch.setattr(edge, "full_tools", lambda: True)
    mcp, listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        assert {t.name for t in asyncio.run(listing())} == {"read_thing", "write_thing"}
        asyncio.run(mcp.call_tool("write_thing", {}, _context()))
        with pytest.raises(EdgeToolNotAllowed):
            asyncio.run(mcp.call_tool("read_unlisted", {}, _context()))
    finally:
        auth_context_var.reset(reset)
    results = {r["resource"]: r["result"] for r in _rows()}
    assert results == {"mcp_tool:write_thing": "success", "mcp_tool:read_unlisted": "error:tool_not_allowed"}


def test_edge_refused_private_history_read_tool_is_audited(seeded_app, edge_config):
    from src.artifacts.recent_opens import PRIVATE_HISTORY_READ_TOOL_NAMES

    name = min(PRIVATE_HISTORY_READ_TOOL_NAMES)
    mcp, _ = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        with pytest.raises(EdgeToolNotAllowed):
            asyncio.run(mcp.call_tool(name, {}, _context()))
    finally:
        auth_context_var.reset(reset)
    rows = [r for r in _rows() if r["resource"] == f"mcp_tool:{name}"]
    assert [r["result"] for r in rows] == ["error:tool_not_allowed"]
    assert "args_hash" not in _params(rows[0])


def test_non_edge_caller_is_unchanged(seeded_app, edge_config):
    mcp, listing = _build()
    reset = _as_client("some-other-client")
    try:
        assert {t.name for t in asyncio.run(listing())} == {"read_thing", "write_thing", "read_unlisted"}
        asyncio.run(mcp.call_tool("write_thing", {}, _context()))
    finally:
        auth_context_var.reset(reset)
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["result"] == "success"
    assert not {"edge_subject", "edge_request_id"} & set(_params(rows[0]))


def test_edge_profile_drops_admin_and_session_gated_tools(seeded_app, monkeypatch):
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, INTERACTIVE_SESSION_ONLY_TOOL_NAMES

    admin_name = min(ADMIN_TOOL_NAMES)
    session_name = min(INTERACTIVE_SESSION_ONLY_TOOL_NAMES)
    mcp = MCPServer("edge-gates", instructions="t")
    for name in (admin_name, session_name, "read_thing"):
        mcp.add_tool(lambda: "ok", name=name, annotations=ToolAnnotations(read_only_hint=True))
    listing = install_passthrough(mcp, caller_id_fn=lambda: USER, caller_has_interactive_session_fn=lambda: False)
    cfg = edge.EdgeIdentityConfig("h", "r", "u", "i", "a", ("example.com",), (admin_name, session_name, "read_thing"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        names = {tool.name for tool in asyncio.run(listing())}
        for name in (admin_name, session_name):
            with pytest.raises(EdgeToolNotAllowed):
                asyncio.run(mcp.call_tool(name, {}, _context()))
    finally:
        auth_context_var.reset(reset)
    assert names == {"read_thing"}


def _passthrough_rows(monkeypatch, rows):
    from app.api.mcp import tools_generator as tg

    catalog = tg.PassthroughCatalog(
        serveable={row["exposed_name"]: row for row in rows},
        by_tool_id={row["tool_id"]: row for row in rows},
        sources={"src-1": {"name": "upstream"}},
    )
    monkeypatch.setattr(tg, "passthrough_catalog", lambda *_a, **_k: catalog)
    monkeypatch.setattr(tg, "_visible_catalog_rows", lambda cat, *_a, **_k: list(cat.by_tool_id.values()))
    calls = []

    async def _forward(**kwargs):
        calls.append(kwargs)
        return "forwarded"

    monkeypatch.setattr(tg, "_forward_with_gates", _forward)
    return calls


def _row(name, mutating=False):
    return {
        "tool_id": f"src-1.{name}",
        "source_id": "src-1",
        "exposed_name": name,
        "original_name": name,
        "mutating": mutating,
        "input_schema": {"type": "object", "properties": {}},
    }


def test_edge_serves_allowlisted_read_only_passthrough_tool(seeded_app, monkeypatch):
    calls = _passthrough_rows(monkeypatch, [_row("pt_read"), _row("pt_write", mutating=True), _row("pt_unlisted")])
    cfg = edge.EdgeIdentityConfig("h", "r", "u", "i", "a", ("example.com",), ("read_thing", "pt_read", "pt_write"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    mcp, listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        assert {t.name for t in asyncio.run(listing())} == {"read_thing", "pt_read"}
        asyncio.run(mcp.call_tool("pt_read", {}, _context()))
        for name in ("pt_write", "pt_unlisted"):
            with pytest.raises(EdgeToolNotAllowed):
                asyncio.run(mcp.call_tool(name, {}, _context()))
    finally:
        auth_context_var.reset(reset)
    assert [c["tool_id"] for c in calls] == ["src-1.pt_read"]


def test_edge_refuses_tool_that_turned_mutating_before_the_call(seeded_app, monkeypatch):
    from app.api.mcp import tools_generator as tg

    real_forward = tg._forward_with_gates
    _passthrough_rows(monkeypatch, [_row("pt_read")])
    monkeypatch.setattr(tg, "_forward_with_gates", real_forward)
    fresh = {**_row("pt_read", mutating=True), "mode": tg.PASSTHROUGH, "enabled": True}
    monkeypatch.setattr(tg, "tool_registry_repo", lambda: SimpleNamespace(get=lambda _tool_id: fresh))
    cfg = edge.EdgeIdentityConfig("h", "r", "u", "i", "a", ("example.com",), ("read_thing", "pt_read"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    mcp, _listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        with pytest.raises(EdgeToolNotAllowed):
            asyncio.run(mcp.call_tool("pt_read", {}, _context()))
    finally:
        auth_context_var.reset(reset)


def test_edge_hides_passthrough_tool_the_caller_is_not_granted(seeded_app, monkeypatch):
    from app.api.mcp import tools_generator as tg

    _passthrough_rows(monkeypatch, [_row("pt_read")])
    monkeypatch.setattr(tg, "_visible_catalog_rows", lambda *_a, **_k: [])
    cfg = edge.EdgeIdentityConfig("h", "r", "u", "i", "a", ("example.com",), ("read_thing", "pt_read"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    mcp, listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        assert [t.name for t in asyncio.run(listing())] == ["read_thing"]
        with pytest.raises(EdgeToolNotAllowed):
            asyncio.run(mcp.call_tool("pt_read", {}, _context()))
    finally:
        auth_context_var.reset(reset)


def test_edge_lists_and_calls_passthrough_without_admin_rights(seeded_app, monkeypatch):
    from app.api.mcp import tools_generator as tg
    from app.api.mcp_policy import CallerAuthority

    calls = _passthrough_rows(monkeypatch, [_row("pt_read")])
    seen = []

    def _rows_for(cat, caller, *_a, **_k):
        seen.append(caller)
        return list(cat.by_tool_id.values())

    monkeypatch.setattr(tg, "_visible_catalog_rows", _rows_for)
    monkeypatch.setattr(tg, "_active_caller", lambda caller: caller)
    cfg = edge.EdgeIdentityConfig("h", "r", "u", "i", "a", ("example.com",), ("read_thing", "pt_read"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    mcp, listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        assert {t.name for t in asyncio.run(listing())} == {"read_thing", "pt_read"}
        asyncio.run(mcp.call_tool("pt_read", {}, _context()))
    finally:
        auth_context_var.reset(reset)
    non_admin = CallerAuthority(user_id=USER)
    assert seen and all(c == non_admin for c in seen)
    assert [c["caller"] for c in calls] == [non_admin]
