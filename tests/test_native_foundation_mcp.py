from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from app.auth.jwt import verify_token
from app.chat.relay import Relay
from app.chat.types import Surface
from src.db import get_system_db
from src.repositories import agents_repo, chat_session_repo, ticket_repo
from src.repositories.users import UserRepository

FOUNDATION_PATH = "/api/broker/agnes-foundation"


def _scripted_upstream(captured: list, status: int = 200, body: bytes = b"{}", ctype: str = "application/json"):
    class _Resp:
        status_code = status
        reason_phrase = "OK"
        headers = {"content-type": ctype}
        content = body

        async def aread(self):
            return body

        async def aclose(self):
            return None

        async def aiter_bytes(self):
            yield body

    class _Client:
        def build_request(self, method, url, content=None, headers=None):
            captured.append({"method": method, "url": url, "content": content, "headers": headers})
            return (method, url)

        async def send(self, req, stream=False):
            return _Resp()

        async def aclose(self):
            return None

    return _Client()


async def _raw_request(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(request)
    await writer.drain()
    data = b""
    while True:
        chunk = await asyncio.wait_for(reader.read(4096), timeout=5)
        if not chunk:
            break
        data += chunk
        if b"\r\n\r\n" in data:
            head, _, rest = data.partition(b"\r\n\r\n")
            length = [ln for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length:")]
            if length and len(rest) >= int(length[0].split(b":")[1]):
                break
    writer.close()
    return data


def _relay_roundtrip(request: bytes, *, tickets: dict | None = None, status: int = 200):
    captured: list = []

    async def _run():
        r = Relay(server_url="http://agnes:8000")
        r.set_tickets(**(tickets or {"main": "TOKMAIN", "mcp": "TOKMCP", "foundation_mcp": "TOKFOUND"}))
        port = await r.start()
        r._client = _scripted_upstream(captured, status=status)
        try:
            return await _raw_request(port, request)
        finally:
            await r.stop()

    return asyncio.run(_run()), captured


@pytest.mark.parametrize(
    "body,status",
    [
        pytest.param(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}', 200, id="tools"),
        pytest.param(b'{"jsonrpc":"2.0","id":1,"method":"server/discover"}', 200, id="discovery"),
        pytest.param(b'{"jsonrpc":"2.0","method":"notifications/initialized"}', 202, id="notification"),
    ],
)
def test_relay_forwards_foundation_posts_on_the_foundation_ticket_only(body, status):
    response, captured = _relay_roundtrip(
        b"POST /agnes-foundation HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer sdk-dummy\r\n"
        b"Content-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body,
        status=status,
    )
    assert response.startswith(f"HTTP/1.1 {status}".encode())
    assert b"\r\nConnection: close\r\n" in response
    assert len(captured) == 1
    call = captured[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://agnes:8000/api/broker/agnes-foundation"
    assert call["content"] == body
    assert call["headers"]["Authorization"] == "Bearer TOKFOUND"
    assert "TOKMAIN" not in json.dumps(call["headers"])
    assert "TOKMCP" not in json.dumps(call["headers"])
    assert "sdk-dummy" not in json.dumps(call["headers"])


@pytest.mark.parametrize(
    "path",
    [
        "/agnes-foundation/",
        "/agnes-foundation/extra",
        "/agnes-foundation/../agnes-api/api/catalog",
        "/agnes-foundation?x=1",
    ],
)
def test_relay_refuses_every_foundation_path_but_the_exact_one(path):
    response, captured = _relay_roundtrip(f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{{}}".encode())
    assert captured == [], "nothing may reach the broker on a non-exact foundation path"
    assert not response.startswith(b"HTTP/1.1 200")
    assert b"\r\nConnection: close\r\n" in response


def test_relay_without_a_foundation_ticket_fails_closed():
    response, captured = _relay_roundtrip(
        b"POST /agnes-foundation HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}",
        tickets={"main": "TOKMAIN", "mcp": "TOKMCP"},
    )
    assert response.startswith(b"HTTP/1.1 503")
    assert b"\r\nConnection: close\r\n" in response
    assert captured == []


def test_no_other_prefix_ever_carries_the_foundation_ticket():
    r = Relay(server_url="http://agnes:8000")
    r.set_tickets(main="TOKMAIN", mcp="TOKMCP", data_apps="TOKAPPS", git="TOKGIT", foundation_mcp="TOKFOUND")
    assert r._ticket_for_path("/agnes-foundation") == "TOKFOUND"
    for path in ("/agnes-api/x", "/agnes-mcp/x", "/data-apps/x", "/data-apps.git/x", "/git/x", "/anthropic/v1/x"):
        assert r._ticket_for_path(path) != "TOKFOUND", path
    assert r._ticket_for_path("/agnes-foundation") not in {"TOKMAIN", "TOKMCP", "TOKAPPS", "TOKGIT"}


def test_dispatch_frame_arms_the_relay_with_the_foundation_ticket(monkeypatch):
    from app.chat import runner

    relay = Relay(server_url="http://agnes:8000")
    monkeypatch.setattr(runner, "_relay", relay)
    asyncio.run(
        runner._dispatch_frame(
            {"type": "ticket_push", "main": "M", "mcp": "C", "data_apps": "D", "foundation_mcp": "F"}, asyncio.Queue()
        )
    )
    assert relay._ticket_for_path("/agnes-foundation") == "F"

    asyncio.run(runner._dispatch_frame({"type": "ticket_push", "main": "M", "mcp": "C"}, asyncio.Queue()))
    assert relay._ticket_for_path("/agnes-foundation") in ("", None), "an older frame must not keep a stale ticket"


def test_agnes_mcp_servers_registers_the_foundation_http_server_through_the_relay(monkeypatch):
    from app.chat import runner

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:5000/agnes-api")
    monkeypatch.setenv("AGNES_TOKEN", "must-never-appear")
    servers = runner._agnes_mcp_servers()

    assert set(servers) == {"agnes", "agnes-foundation"}
    assert servers["agnes"]["type"] == "stdio", "the stdio server stays registered for its local tools"
    assert servers["agnes"]["args"] == ["mcp"]
    assert servers["agnes-foundation"] == {"type": "http", "url": "http://127.0.0.1:5000/agnes-foundation"}
    assert "must-never-appear" not in json.dumps(servers)


def test_agnes_mcp_servers_never_points_the_sdk_at_the_real_server(monkeypatch):
    from app.chat import runner

    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example.com")
    assert set(runner._agnes_mcp_servers()) == {"agnes"}


def test_the_foundation_server_name_is_reserved_against_workspace_shadowing():
    from app.chat import runner

    assert runner._FOUNDATION_MCP_SERVER_NAME in runner._reserved_mcp_server_names()


def test_foundation_allowlist_matches_the_http_surfaces_read_only_annotations():
    pytest.importorskip("mcp", reason="mcp package not installed")
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, FOUNDATION_TOOL_NAMES, register_foundation_tools
    from app.chat import runner

    mcp = MCPServer("probe")
    register_foundation_tools(mcp, base_url="http://probe", headers_fn=dict)
    tools = asyncio.run(mcp.list_tools())
    expected = {
        t.name
        for t in tools
        if t.name in FOUNDATION_TOOL_NAMES
        and t.name not in ADMIN_TOOL_NAMES
        and t.annotations is not None
        and t.annotations.read_only_hint is True
        and not t.annotations.open_world_hint
    }
    assert expected == set(runner._READ_ONLY_FOUNDATION_MCP_TOOLS), (
        "app/chat/runner.py::_READ_ONLY_FOUNDATION_MCP_TOOLS drifted from the foundation tools' "
        "readOnlyHint annotations — the sandbox's approval gate reads the copy"
    )


def test_the_gate_lets_a_foundation_read_through_and_asks_for_everything_else():
    from app.chat import runner

    assert runner._mcp_tool_is_read_only("mcp__agnes-foundation__whoami")
    assert runner._mcp_tool_is_read_only("mcp__agnes-foundation__certified_query_run")
    assert not runner._mcp_tool_is_read_only("mcp__agnes-foundation__data_app_deploy")
    assert not runner._mcp_tool_is_read_only("mcp__agnes-foundation__admin_config_surface")
    assert not runner._mcp_tool_is_read_only("mcp__some-plugin__whoami")
    assert not runner._mcp_tool_is_read_only("mcp__agnes__whoami")


def _foundation_ticket_push():
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager, LiveSession
    from app.chat.types import SessionState
    from tests.chat_fakes import FakeProvider

    pushed = []

    class _Stdin:
        def write(self, data):
            pushed.append(json.loads(data))

        async def drain(self):
            return None

    class _Handle:
        stdin = _Stdin()

    repo = chat_session_repo()
    session = repo.create_session(user_email="analyst@test.com", surface=Surface.WEB)
    live = LiveSession(
        chat_id=session.id,
        user_email=session.user_email,
        state=SessionState.ACTIVE,
        handle=_Handle(),
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
    )
    manager = ChatManager(provider=FakeProvider(), workdir_mgr=MagicMock(), repo=repo, config=ChatConfig())
    asyncio.run(manager._push_ticket_frame(live))
    assert len(pushed) == 1
    return pushed[0]


def test_the_manager_pushes_a_foundation_ticket_with_its_own_scope(e2e_env):
    frame = _foundation_ticket_push()

    assert set(frame) >= {"main", "mcp", "data_apps", "foundation_mcp"}
    assert ticket_repo().resolve(frame["foundation_mcp"])["scope"] == "foundation_mcp"
    assert len({frame["main"], frame["mcp"], frame["data_apps"], frame["foundation_mcp"]}) == 4


def _native_session(email: str = "analyst@test.com", agent_id: str | None = None) -> str:
    return chat_session_repo().create_session(user_email=email, surface=Surface.WEB, agent_id=agent_id).id


def _ticket(session_id: str, scope: str) -> dict:
    return {"Authorization": f"Bearer {ticket_repo().mint(session_id, scope, ttl_seconds=300)}"}


@pytest.mark.parametrize("scope", ["main", "mcp", "data_apps", "git", "llm", "kai_mcp", "kai_session", "kai_otlp"])
def test_no_other_scope_opens_the_foundation_route(seeded_app, scope):
    session_id = _native_session()
    resp = seeded_app["client"].post(FOUNDATION_PATH, headers=_ticket(session_id, scope), content=b"{}")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "ticket_scope_mismatch"


def test_the_foundation_route_needs_a_ticket(seeded_app):
    assert seeded_app["client"].post(FOUNDATION_PATH, content=b"{}").status_code == 401
    assert (
        seeded_app["client"].post(FOUNDATION_PATH, headers={"Authorization": "Bearer nope"}, content=b"{}").status_code
        == 401
    )


@pytest.mark.parametrize(
    "path,body",
    [
        ("/api/broker/agnes-api", {"method": "GET", "path": "/api/catalog"}),
        ("/api/broker/agnes-mcp", {"method": "GET", "path": "/api/catalog"}),
        ("/api/broker/data-apps", {"method": "GET", "path": "/api/data-apps"}),
        ("/api/broker/anthropic/v1/messages", {}),
        ("/api/broker/otlp/v1/traces", {}),
        ("/api/broker/data-apps.git/some-app/info/refs", {}),
        ("/api/broker/git/github.com/o/r/info/refs", {}),
    ],
)
def test_a_foundation_ticket_opens_no_other_broker_route(seeded_app, path, body):
    session_id = _native_session()
    resp = seeded_app["client"].post(path, headers=_ticket(session_id, "foundation_mcp"), json=body)
    assert resp.status_code in (401, 403, 404, 405), (path, resp.status_code, resp.text[:200])
    assert resp.status_code != 200


def test_a_foundation_ticket_is_not_a_login_or_api_credential(seeded_app):
    session_id = _native_session()
    headers = _ticket(session_id, "foundation_mcp")
    for path in ("/api/me", "/api/catalog", "/api/mcp/http/"):
        assert seeded_app["client"].get(path, headers=headers).status_code in (401, 403, 404, 405), path


@pytest.fixture
def forwarded(monkeypatch):
    from app.api import sandbox_foundation as foundation

    captured: list = []

    class _Upstream:
        status_code = 200
        headers = {"content-type": "application/json", "mcp-session-id": "s1"}

        async def aiter_bytes(self):
            yield b'{"jsonrpc":"2.0","id":1,"result":{}}'

        async def aclose(self):
            return None

    class _Client:
        def __init__(self, *a, **kw):
            captured.append({"client": kw})

        def build_request(self, method, url, headers=None, content=None):
            captured.append({"method": method, "url": url, "headers": headers, "content": content})
            return object()

        async def send(self, req, stream=False):
            return _Upstream()

        async def aclose(self):
            return None

    monkeypatch.setattr(foundation.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(foundation, "_mcp_internal_base", lambda: "http://mcp.invalid")
    return captured


def test_a_foundation_ticket_reaches_the_foundation_transport_as_the_chat_user(seeded_app, forwarded):
    session_id = _native_session()
    resp = seeded_app["client"].post(
        FOUNDATION_PATH,
        headers={**_ticket(session_id, "foundation_mcp"), "X-Forwarded-For": "6.6.6.6"},
        content=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["mcp-session-id"] == "s1"
    sent = [c for c in forwarded if "method" in c]
    assert len(sent) == 1
    assert sent[0]["method"] == "POST"
    assert sent[0]["url"] == "/api/mcp/http/"
    assert sent[0]["content"] == b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    assert "x-forwarded-for" not in {k.lower() for k in sent[0]["headers"]}

    token = sent[0]["headers"]["Authorization"].removeprefix("Bearer ")
    claims = verify_token(token)
    assert claims["sub"] == "analyst1"
    assert claims["chat_session_id"] == session_id
    assert claims["scope"] == "chat"
    assert claims["typ"] == "session"


@pytest.fixture
def foundation_switch_off(monkeypatch):
    from app import instance_config

    real_get_value = instance_config.get_value

    def get_value(*keys, default=None):
        if keys == ("chat", "foundation_mcp_enabled"):
            return False
        return real_get_value(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", get_value)


def test_the_foundation_route_refuses_cleanly_when_the_switch_is_off(seeded_app, forwarded, foundation_switch_off):
    session_id = _native_session()
    resp = seeded_app["client"].post(FOUNDATION_PATH, headers=_ticket(session_id, "foundation_mcp"), content=b"{}")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "foundation_mcp_disabled"
    assert [c for c in forwarded if "method" in c] == []


def test_the_switch_does_not_soften_the_scope_check(seeded_app, foundation_switch_off):
    session_id = _native_session()
    resp = seeded_app["client"].post(FOUNDATION_PATH, headers=_ticket(session_id, "main"), content=b"{}")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "ticket_scope_mismatch"


def test_the_manager_mints_no_foundation_ticket_when_the_switch_is_off(e2e_env, foundation_switch_off):
    frame = _foundation_ticket_push()
    assert "foundation_mcp" not in frame
    assert set(frame) >= {"main", "mcp", "data_apps"}


def test_the_brokered_token_is_registered_for_the_foundation_transport_and_labelled_native(seeded_app):
    from app.api import sandbox_foundation as foundation
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID, AgnesMCPOAuthProvider

    session_id = _native_session()
    token = foundation._mint_mcp_access_token(session_id, native_sandbox=True)
    accepted = asyncio.run(AgnesMCPOAuthProvider().load_access_token(token))
    assert accepted is not None
    assert accepted.client_id == NATIVE_SANDBOX_BROKER_CLIENT_ID
    assert accepted.subject == "analyst1"


def test_the_brokered_token_resolves_to_the_chat_user_on_the_stack_surface_with_the_admin_gate_closed(seeded_app):
    from app.api import sandbox_foundation as foundation
    from app.auth.pat_resolver import resolve_token_to_user

    session_id = _native_session("admin@test.com")
    token = foundation._mint_mcp_access_token(session_id, native_sandbox=True)
    user, reason = resolve_token_to_user(None, token)
    assert reason is None
    assert user["id"] == "admin1"
    assert user["credential_surface"] == "stack"
    assert user["admin_gate_closed"] is True


def test_an_admin_chat_user_reaches_no_require_admin_route_through_the_brokered_token(seeded_app):
    from app.api import sandbox_foundation as foundation

    client = seeded_app["client"]
    admin_route = "/api/admin/server-config"
    assert client.get(admin_route, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).status_code == 200

    session_id = _native_session("admin@test.com")
    token = foundation._mint_mcp_access_token(session_id, native_sandbox=True)
    refused = client.get(admin_route, headers={"Authorization": f"Bearer {token}"})
    assert refused.status_code == 403
    from app.api import kai as kai_mod

    kai_token = kai_mod._mint_mcp_access_token(session_id)
    assert client.get(admin_route, headers={"Authorization": f"Bearer {kai_token}"}).status_code == 200


def _make_user():
    tag = uuid.uuid4().hex[:8]
    conn = get_system_db()
    UserRepository(conn).create(id=f"nf_user_{tag}", email=f"nf_{tag}@test.com", name="NF")
    conn.close()
    return f"nf_user_{tag}", f"nf_{tag}@test.com"


def _make_agent(owner_id: str, **modes) -> str:
    tag = uuid.uuid4().hex[:8]
    agent_id = str(uuid.uuid4())
    kwargs = dict(
        id=agent_id,
        owner_user_id=owner_id,
        name="NF Agent",
        slug=f"nf-agent-{tag}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="all",
        memory_mode="all",
    )
    kwargs.update(modes)
    agents_repo().create(**kwargs)
    return agent_id


def test_a_scope_limited_agent_session_gets_the_restricted_principal_not_the_owner(seeded_app):
    from app.api import sandbox_foundation as foundation
    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.session_principal import AgentPrincipal

    owner_id, email = _make_user()
    agent_id = _make_agent(owner_id, tables_mode="selected")
    session_id = _native_session(email, agent_id=agent_id)

    token = foundation._mint_mcp_access_token(session_id, native_sandbox=True)
    claims = verify_token(token)
    assert claims["typ"] == "agent_session"
    assert claims["sub"] == f"agent-session:{session_id}"
    user, reason = resolve_token_to_user(None, token)
    assert reason is None
    assert isinstance(user, AgentPrincipal)
    assert user.agent_id == agent_id
    assert user.owner_user_id == owner_id


def test_a_foundation_ticket_on_a_co_session_is_refused(seeded_app, monkeypatch):
    from fastapi import HTTPException

    from app.api import sandbox_foundation as foundation

    session_id = _native_session()
    real = chat_session_repo().get_session(session_id)

    class _CoSession:
        user_email = real.user_email
        is_co_session = True
        agent_id = None

    monkeypatch.setattr(
        foundation, "chat_session_repo", lambda: type("R", (), {"get_session": staticmethod(lambda _s: _CoSession())})()
    )
    with pytest.raises(HTTPException) as exc:
        foundation._mint_mcp_access_token(session_id, native_sandbox=True)
    assert (exc.value.status_code, exc.value.detail) == (403, "mcp_not_available_to_co_session")


def test_a_deleted_session_cuts_the_foundation_route_off(seeded_app, forwarded):
    headers = _ticket("chat_that_never_existed", "foundation_mcp")
    resp = seeded_app["client"].post(FOUNDATION_PATH, headers=headers, content=b"{}")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "ticket_session_not_found"
    assert not [c for c in forwarded if "method" in c]


@pytest.fixture
def live_foundation_stack(seeded_app_fresh, monkeypatch):
    real_client = httpx.AsyncClient
    app = seeded_app_fresh["client"].app

    def _in_process(*args, **kwargs):
        kwargs.pop("transport", None)
        kwargs.setdefault("base_url", "http://localhost:8000")
        return real_client(transport=httpx.ASGITransport(app=app), **kwargs)

    from app.api import sandbox_foundation as foundation

    monkeypatch.setattr(foundation.httpx, "AsyncClient", _in_process)
    return seeded_app_fresh


def _rpc(client, headers, method, params=None, rpc_id=1):
    return client.post(
        FOUNDATION_PATH,
        headers={**headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
        content=json.dumps({"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {}}).encode(),
    )


def _rpc_result(resp) -> dict:
    assert resp.status_code == 200, resp.text
    text = resp.text
    if text.startswith("event:") or "\ndata:" in text:
        text = [ln for ln in text.splitlines() if ln.startswith("data:")][-1][5:].strip()
    return json.loads(text)


def test_the_live_foundation_surface_is_served_to_a_native_ticket(live_foundation_stack):
    with live_foundation_stack["client"] as client:
        session_id = _native_session()
        headers = _ticket(session_id, "foundation_mcp")
        listed = _rpc_result(_rpc(client, headers, "tools/list"))
        names = {t["name"] for t in listed["result"]["tools"]}
        assert {"whoami", "server_info", "catalog"} <= names

        called = _rpc_result(
            _rpc(client, headers, "tools/call", {"name": "whoami", "arguments": {}}, rpc_id=2),
        )
        payload = json.dumps(called["result"])
        assert "analyst@test.com" in payload, "the tool must run as the chat's own user"


def test_the_live_foundation_surface_refuses_admin_tools_to_an_admin_chat_user(live_foundation_stack):
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    with live_foundation_stack["client"] as client:
        session_id = _native_session("admin@test.com")
        headers = _ticket(session_id, "foundation_mcp")
        listed = _rpc_result(_rpc(client, headers, "tools/list"))
        names = {t["name"] for t in listed["result"]["tools"]}
        assert "whoami" in names
        assert not (names & set(ADMIN_TOOL_NAMES)), "closed admin tools must not be advertised"
        called = _rpc_result(
            _rpc(client, headers, "tools/call", {"name": "admin_config_surface", "arguments": {}}, rpc_id=3),
        )
        assert called["result"]["isError"] is True
        assert "Admin access required" in json.dumps(called["result"])
        called_gated_tool = _rpc_result(
            _rpc(client, headers, "tools/call", {"name": "issue_queue_list", "arguments": {}}, rpc_id=4),
        )
        assert called_gated_tool["result"]["isError"] is True
        assert "Admin access required" in json.dumps(called_gated_tool["result"])


def test_an_admin_gate_that_cannot_be_resolved_reads_as_closed():
    from app.api.mcp.tools_generator import _admin_gate_is_closed

    def _boom():
        raise RuntimeError("no token context")

    assert _admin_gate_is_closed(None) is False
    assert _admin_gate_is_closed(lambda: False) is False
    assert _admin_gate_is_closed(lambda: True) is True
    assert _admin_gate_is_closed(_boom) is True


def test_the_brokered_token_reads_as_no_admin_anywhere_not_only_on_require_admin_routes(seeded_app):
    from app.api import sandbox_foundation as foundation

    client = seeded_app["client"]
    own = client.get("/api/me", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).json()
    assert own["is_admin"] is True

    token = foundation._mint_mcp_access_token(_native_session("admin@test.com"), native_sandbox=True)
    me = client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["is_admin"] is False
    assert me["admin_elevated"] is False


def test_the_admin_closure_is_subject_scoped_and_ends_with_the_request(seeded_app):
    from app.auth.access import is_user_admin
    from app.auth.admin_gate import close_for_request, reset_for_request
    from app.auth.elevation import elevation_paused
    from src.repositories import users_repo

    admin_id = users_repo().get_by_email("admin@test.com")["id"]
    other_id = users_repo().get_by_email("analyst@test.com")["id"]
    assert is_user_admin(admin_id) is True
    token = close_for_request(admin_id)
    try:
        assert is_user_admin(admin_id) is False
        assert elevation_paused(admin_id) is True
        assert elevation_paused(other_id) is False
    finally:
        reset_for_request(token)
    assert is_user_admin(admin_id) is True


def test_a_token_without_the_claim_leaves_the_admin_gate_open(seeded_app):
    from app.middleware.admin_gate_closed import _closed_subject

    assert _closed_subject(seeded_app["admin_token"]) is None
    assert _closed_subject("not-a-jwt") is None


def test_the_bearer_scheme_is_read_the_same_way_by_the_gate_and_by_authentication(seeded_app):
    from app.api import sandbox_foundation as foundation

    client = seeded_app["client"]
    token = foundation._mint_mcp_access_token(_native_session("admin@test.com"), native_sandbox=True)
    for scheme in ("Bearer", "bearer", "BEARER"):
        me = client.get("/api/me", headers={"Authorization": f"{scheme} {token}"}).json()
        assert me["is_admin"] is False
    own = client.get("/api/me", headers={"Authorization": f"bearer {seeded_app['admin_token']}"}).json()
    assert own["is_admin"] is True


@pytest.fixture
def kai_enabled(monkeypatch):
    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "k" * 48)
    monkeypatch.setenv("KAI_HOST_JWT_ISSUER", "agnes-test")
    monkeypatch.setenv("KAI_HOST_JWT_AUDIENCE", "kai-agent-test")
    monkeypatch.setenv("KAI_TENANT_ID", "tenant-test")
    monkeypatch.setenv("KAI_BROKER_MCP_ENABLED", "1")


def test_a_foundation_ticket_cannot_reach_the_kai_surface(seeded_app, kai_enabled):
    session_id = _native_session()
    headers = _ticket(session_id, "foundation_mcp")
    refused = seeded_app["client"].post("/api/kai/mcp", headers=headers, content=b"{}")
    assert refused.status_code == 401
    assert refused.json()["detail"] == "ticket_scope_mismatch"
    for path in ("/api/kai/tickets", "/api/kai/workspace"):
        method = seeded_app["client"].post if path.endswith("tickets") else seeded_app["client"].get
        assert method(path, headers=headers).status_code in (401, 403)


def test_the_kai_tool_ticket_cannot_open_the_foundation_route(seeded_app, kai_enabled):
    from app.api import kai as kai_mod

    assert kai_mod._EGRESS_SCOPES["mcp"] == "kai_mcp"
    assert "foundation_mcp" not in kai_mod._EGRESS_SCOPES.values()


def test_kai_and_native_tokens_for_one_session_never_share_a_cache_entry(seeded_app):
    from app.api import kai as kai_mod

    kai_mod._mcp_token_cache.clear()
    session_id = _native_session()
    native = kai_mod._mint_mcp_access_token(session_id, native_sandbox=True)
    kai = kai_mod._mint_mcp_access_token(session_id)
    assert native != kai
    assert verify_token(kai).get("admin_gate_closed") is None
    assert verify_token(kai)["scope"] == "mcp-oauth"
    assert verify_token(native)["admin_gate_closed"] is True
    assert kai_mod._mint_mcp_access_token(session_id, native_sandbox=True) != kai


@pytest.fixture
def chat_admin_reads_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "chat_admin_reads" else real(name))


def _chat_bearer(email: str, agent_id: str | None = None) -> dict:
    from app.api import sandbox_foundation as foundation

    token = foundation._mint_mcp_access_token(_native_session(email, agent_id=agent_id), native_sandbox=True)
    return {"Authorization": f"Bearer {token}"}


def test_switch_off_an_admin_chat_says_the_person_is_admin_and_the_chat_acts_without_admin_rights(seeded_app):
    client = seeded_app["client"]
    auth = _chat_bearer("admin@test.com")
    me = client.get("/api/me", headers=auth).json()
    assert (me["is_admin"], me["person_is_admin"]) == (False, True)
    refused = client.get("/api/admin/server-config", headers=auth)
    assert refused.status_code == 403
    assert refused.json()["detail"].startswith("Admin access required.")
    assert "acts without your admin rights" in refused.json()["detail"]

    analyst = client.get("/api/me", headers=_chat_bearer("analyst@test.com")).json()
    assert (analyst["is_admin"], analyst["person_is_admin"]) == (False, False)


def test_switch_off_a_feature_refusal_in_an_admin_chat_names_the_chat_not_the_account(seeded_app):
    from app.api.data_apps import _AUTHORING_RESOURCE_ID
    from app.auth.access import access_denied_detail
    from app.auth.admin_gate import close_for_request, reset_for_request
    from app.resource_types import ResourceType
    from src.repositories import users_repo

    def detail_for(email: str) -> str:
        token = close_for_request(users_repo().get_by_email(email)["id"])
        try:
            return access_denied_detail(ResourceType.DATA_APP_AUTHORING, _AUTHORING_RESOURCE_ID)
        finally:
            reset_for_request(token)

    assert "acts without your admin rights" in detail_for("admin@test.com")
    assert "not enabled for your account" in detail_for("analyst@test.com")
    assert "not enabled for your account" in access_denied_detail(
        ResourceType.DATA_APP_AUTHORING, _AUTHORING_RESOURCE_ID
    )


def test_switch_on_an_admins_own_web_chat_reads_with_admin_rights_and_still_writes_without(
    seeded_app, chat_admin_reads_on
):
    client = seeded_app["client"]
    auth = _chat_bearer("admin@test.com")
    me = client.get("/api/me", headers=auth).json()
    assert (me["is_admin"], me["person_is_admin"]) == (True, True)
    assert client.get("/api/me/effective-access", headers=auth).json()["is_admin"] is True
    assert client.get("/api/admin/server-config", headers=auth).status_code == 200
    write = client.post("/api/admin/server-config", headers=auth, json={})
    assert write.status_code == 403
    assert "acts without your admin rights" in write.json()["detail"]


def test_switch_on_the_sandbox_cli_and_the_tools_agree(seeded_app, chat_admin_reads_on):
    session_id = _native_session("admin@test.com")
    replayed = seeded_app["client"].post(
        "/api/broker/agnes-api", headers=_ticket(session_id, "main"), json={"method": "GET", "path": "/api/me"}
    )
    assert replayed.status_code == 200
    assert replayed.json()["is_admin"] is True


def test_switch_on_a_non_admin_chat_is_unchanged(seeded_app, chat_admin_reads_on):
    client = seeded_app["client"]
    auth = _chat_bearer("analyst@test.com")
    me = client.get("/api/me", headers=auth).json()
    assert (me["is_admin"], me["person_is_admin"]) == (False, False)
    assert client.get("/api/admin/server-config", headers=auth).status_code == 403


def test_switch_on_an_admins_scoped_agent_session_stays_restricted(seeded_app, chat_admin_reads_on):
    from src.repositories import users_repo

    admin_id = users_repo().get_by_email("admin@test.com")["id"]
    agent_id = _make_agent(admin_id, tables_mode="selected")
    auth = _chat_bearer("admin@test.com", agent_id=agent_id)
    assert seeded_app["client"].get("/api/me", headers=auth).json()["is_admin"] is False
    assert seeded_app["client"].get("/api/admin/server-config", headers=auth).status_code == 403


def _fake_session(**overrides):
    from types import SimpleNamespace

    fields = dict(
        user_email="admin@test.com",
        surface=Surface.WEB,
        is_co_session=False,
        channel_thread_id=None,
        delegated_from=None,
        delegation_depth=0,
        profile=None,
        agent_id=None,
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({}, True),
        ({"is_co_session": True}, False),
        ({"channel_thread_id": "thread-1"}, False),
        ({"delegated_from": "parent-1"}, False),
        ({"delegation_depth": 1}, False),
        ({"surface": Surface.SLACK_DM}, False),
        ({"surface": Surface.API}, False),
        ({"user_email": "analyst@test.com"}, False),
    ],
)
def test_only_the_persons_own_single_person_web_chat_is_in_scope(seeded_app, monkeypatch, overrides, expected):
    import src.repositories as repositories
    from app.auth.admin_gate import is_own_web_chat
    from src.repositories import users_repo

    session = _fake_session(**overrides)
    monkeypatch.setattr(
        repositories, "chat_session_repo", lambda: type("R", (), {"get_session": staticmethod(lambda _s: session)})()
    )
    admin_id = users_repo().get_by_email("admin@test.com")["id"]
    assert is_own_web_chat("s1", admin_id) is expected


def test_the_opening_needs_a_read_a_chat_identity_token_and_the_switch(monkeypatch):
    import app.auth.admin_gate as admin_gate
    from app import switches

    monkeypatch.setattr(admin_gate, "is_own_web_chat", lambda _s, _u: True)
    chat = {"admin_gate_closed": True, "scope": "chat", "typ": "session", "chat_session_id": "s1", "sub": "admin1"}
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "chat_admin_reads" else real(name))
    assert admin_gate.chat_admin_reads_open(chat, "GET") is True
    assert admin_gate.chat_admin_reads_open(chat, "HEAD") is True
    for method in ("POST", "PUT", "PATCH", "DELETE", ""):
        assert admin_gate.chat_admin_reads_open(chat, method) is False
    assert admin_gate.chat_admin_reads_open({**chat, "scope": "mcp-oauth"}, "GET") is False
    assert admin_gate.chat_admin_reads_open({**chat, "typ": "agent_session"}, "GET") is False
    assert admin_gate.chat_admin_reads_open({**chat, "typ": "co_session"}, "GET") is False
    assert admin_gate.chat_admin_reads_open({k: v for k, v in chat.items() if k != "chat_session_id"}, "GET") is False
    assert admin_gate.chat_admin_reads_open({**chat, "admin_gate_closed": False}, "GET") is False
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "chat_admin_reads" else real(name))
    assert admin_gate.chat_admin_reads_open(chat, "GET") is False


def test_switch_on_an_admins_own_chat_lists_and_runs_admin_read_tools_but_no_admin_write_tool(
    live_foundation_stack, chat_admin_reads_on
):
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, TOOL_DOCS

    with live_foundation_stack["client"] as client:
        headers = _ticket(_native_session("admin@test.com"), "foundation_mcp")
        tools = _rpc_result(_rpc(client, headers, "tools/list"))["result"]["tools"]
        listed_admin = {t["name"] for t in tools} & set(ADMIN_TOOL_NAMES)
        read_only = {t["name"] for t in tools if (t.get("annotations") or {}).get("readOnlyHint") is True}
        assert "admin_config_surface" in listed_admin
        assert listed_admin <= read_only
        called = _rpc_result(
            _rpc(client, headers, "tools/call", {"name": "admin_config_surface", "arguments": {}}, rpc_id=2),
        )
        assert called["result"].get("isError") is not True
        write = sorted((set(ADMIN_TOOL_NAMES) & set(TOOL_DOCS)) - read_only - {t["name"] for t in tools})[0]
        docs = {
            name: _rpc_result(
                _rpc(client, headers, "tools/call", {"name": "tool_docs", "arguments": {"tool_name": name}}, rpc_id=3)
            )["result"].get("isError")
            is True
            for name in ("admin_config_surface", write)
        }
        assert docs == {"admin_config_surface": False, write: True}
