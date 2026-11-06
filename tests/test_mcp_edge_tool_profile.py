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

from app.api.mcp.tools_generator import install_passthrough, install_tool_call_audit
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
    scope = {"state": {edge.STATE_KEY: edge.EdgeIdentity("sub-1", "a@example.com", USER, "ray-9")}}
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
            with pytest.raises(Exception, match="not available to this client"):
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
    assert set(params) == {"tool", "args_hash", "client", "edge_subject", "edge_request_id"}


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


def test_edge_profile_drops_admin_tools_and_source_instructions(seeded_app, monkeypatch):
    from app.api.mcp import tools_generator
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES
    from src import mcp_source_instructions

    admin_name = min(ADMIN_TOOL_NAMES)
    mcp = MCPServer("edge-admin", instructions="base")
    mcp.add_tool(lambda: "ok", name=admin_name, annotations=ToolAnnotations(read_only_hint=True))
    mcp.add_tool(lambda: "ok", name="read_thing", annotations=ToolAnnotations(read_only_hint=True))
    listing = install_passthrough(mcp, caller_id_fn=lambda: USER)
    cfg = edge.EdgeIdentityConfig("h", "r", "u", "i", "a", ("example.com",), (admin_name, "read_thing"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    monkeypatch.setattr(mcp_source_instructions, "enabled", lambda: True)
    monkeypatch.setattr(mcp_source_instructions, "visible_sources", lambda rows, names, prefixed: ["crm"])
    monkeypatch.setattr(mcp_source_instructions, "block_for", lambda sources: "SOURCE BLOCK")
    monkeypatch.setattr(tools_generator, "passthrough_catalog", lambda _: SimpleNamespace(sources={}, serveable={}))
    monkeypatch.setattr(tools_generator, "_visible_catalog_rows", lambda catalog, caller, agent: [])
    middleware = mcp.__dict__[tools_generator._TOOLS_LIST_FILTER_ATTR]

    async def initialize(_ctx):
        return {"instructions": "base"}

    def run(client_id):
        reset = _as_client(client_id)
        try:
            listed = asyncio.run(listing())
            init = asyncio.run(middleware(SimpleNamespace(method="initialize"), initialize))
        finally:
            auth_context_var.reset(reset)
        return {tool.name for tool in listed}, init["instructions"]

    edge_names, edge_instructions = run(edge.EDGE_CLIENT_ID)
    _, other_instructions = run("some-other-client")
    assert edge_names == {"read_thing"}
    assert edge_instructions == "base"
    assert "SOURCE BLOCK" in other_instructions


def test_edge_profile_keeps_the_normal_visibility_filters(seeded_app, edge_config, monkeypatch):
    from app.api.mcp import foundation_tools

    monkeypatch.setattr(foundation_tools, "feature_hidden_tool_names", lambda: {"read_thing"})
    mcp, listing = _build()
    reset = _as_client(edge.EDGE_CLIENT_ID)
    try:
        names = {tool.name for tool in asyncio.run(listing())}
        with pytest.raises(Exception, match="not available to this client"):
            asyncio.run(mcp.call_tool("read_thing", {}, _context()))
    finally:
        auth_context_var.reset(reset)
    assert "read_thing" not in names
