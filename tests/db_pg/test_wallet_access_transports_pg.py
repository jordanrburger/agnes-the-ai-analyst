from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.auth.jwt import create_access_token
from app.chat import runner
from tests.db_pg.test_wallet_access_api import _access, _agent_pat, _buy_body, _rows, _standing
from tests.db_pg.test_wallet_access_api import env as access_env  # noqa: F401
from tests.db_pg.test_wallet_access_purchase_pg import TOKEN

_API = "/api/v1/wallet/access"


@pytest.fixture
def env(access_env):  # noqa: F811
    return access_env


def _route(monkeypatch, app, bearer: dict) -> None:
    class Client(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            if "transport" not in kwargs:
                kwargs["transport"] = httpx.ASGITransport(app=app)
                if bearer.get("token"):
                    kwargs["headers"] = {**(kwargs.get("headers") or {}), "Authorization": f"Bearer {bearer['token']}"}
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", Client)
    monkeypatch.setenv("AGNES_SERVER", "http://agnes.test")


def _session(user: str, agent_id: str) -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=f"{user}@test.com", surface=Surface.API, agent_id=agent_id).id


def _relay(user: str, session_id: str) -> str:
    return create_access_token(
        user_id=user, email=f"{user}@test.com", extra_claims={"scope": "chat", "chat_session_id": session_id}
    )


def _bearer(header: dict) -> str:
    return header["Authorization"].removeprefix("Bearer ")


def _sse(name: str, token: str, **kwargs):
    import app.api.mcp_http as mcp_mod

    reset = mcp_mod._current_token.set(token)
    try:
        return asyncio.run(getattr(mcp_mod, name)(**kwargs))
    finally:
        mcp_mod._current_token.reset(reset)


def _streamable_tool(app, name: str):
    instance = app.state.mcp_streamable_instance
    assert instance is not None
    return instance._tool_manager.get_tool(name).fn


def _streamable(monkeypatch, app, name: str, token: str, **kwargs):
    monkeypatch.setattr("app.api.mcp_streamable.get_access_token", lambda: SimpleNamespace(token=token))
    return asyncio.run(_streamable_tool(app, name)(**kwargs))


def test_cross_human_call_and_discovery_on_every_surface(env, monkeypatch):
    app = env["client"].app
    mine = _access(agent="ag_x", funder="ua")
    session_b = _session("ub", "ag_x")
    relay_b = _relay("ub", session_b)
    bearer: dict = {}
    _route(monkeypatch, app, bearer)

    rest = env["client"].post(
        f"{_API}/tools/apify_search_actors/call",
        headers={"Authorization": f"Bearer {relay_b}"},
        json={"arguments": {"keywords": "maps"}},
    )
    assert rest.status_code == 404 and rest.json()["error"] == "no_purchased_access"
    listed = env["client"].get(_API, headers={"Authorization": f"Bearer {relay_b}"}).json()
    assert mine["id"] not in {a["access_id"] for a in listed["accesses"]}

    bearer["token"] = relay_b
    native = asyncio.run(runner._access_tool("apify_search_actors", {"keywords": "maps"}))
    assert native["error"] == "no_purchased_access"
    native_list = asyncio.run(runner._access_list({}))
    assert mine["id"] not in {a["access_id"] for a in native_list["accesses"]}
    bearer.clear()

    sse = _sse("apify_search_actors", relay_b, keywords="maps")
    assert sse["error"] == "no_purchased_access"
    sse_list = _sse("wallet_access_list", relay_b)
    assert mine["id"] not in {a["access_id"] for a in sse_list["accesses"]}
    explicit = _sse("apify_search_actors", relay_b, keywords="maps", access_id=mine["id"])
    assert explicit["error"] == "access_not_found"

    streamable = _streamable(monkeypatch, app, "apify_search_actors", relay_b, keywords="maps")
    assert streamable["error"] == "no_purchased_access"
    streamable_list = _streamable(monkeypatch, app, "wallet_access_list", relay_b)
    assert mine["id"] not in {a["access_id"] for a in streamable_list["accesses"]}

    bearer["token"] = relay_b
    managed = [
        asyncio.run(runner._access_share({"access_id": mine["id"], "sharing": ["everyone"]})),
        asyncio.run(runner._access_usage({"access_id": mine["id"]})),
    ]
    bearer.clear()
    managed += [
        _sse("wallet_access_share", relay_b, access_id=mine["id"], sharing=["everyone"]),
        _sse("wallet_access_usage", relay_b, access_id=mine["id"]),
        _streamable(monkeypatch, app, "wallet_access_share", relay_b, access_id=mine["id"], sharing=["everyone"]),
        _streamable(monkeypatch, app, "wallet_access_usage", relay_b, access_id=mine["id"]),
    ]
    assert [(m["error"], m["http_status"]) for m in managed] == [("access_not_found", 404)] * 6
    from src.repositories import wallet_access_repo

    after = wallet_access_repo().get_access(mine["id"])
    assert after["share_everyone"] is False
    assert _rows(env, "SELECT * FROM purchased_access_groups WHERE access_id = :a", a=mine["id"]) == []

    assert env["apify"].rpc_methods().count("tools/call") == 0
    owned = _sse("apify_search_actors", _bearer(_agent_pat("ag_x", "ua")), keywords="maps")
    assert owned["ok"] is True and owned["access_id"] == mine["id"]


def test_sse_and_streamable_hit_same_executor(env, monkeypatch):
    app = env["client"].app
    access = _access()
    _route(monkeypatch, app, {})
    person = create_access_token("ua", "ua@test.com")
    via_sse = _sse("apify_search_actors", person, keywords="maps")
    via_streamable = _streamable(monkeypatch, app, "apify_search_actors", person, keywords="maps")
    assert via_sse["ok"] is True and via_streamable["ok"] is True
    assert via_sse["access_id"] == via_streamable["access_id"] == access["id"]
    assert TOKEN not in json.dumps(via_sse) and TOKEN not in json.dumps(via_streamable)
    rows = _rows(env, "SELECT id, reported_transport, outcome, tool FROM access_usage ORDER BY started_at")
    assert [(r["id"], r["reported_transport"], r["outcome"], r["tool"]) for r in rows] == [
        (via_sse["usage_id"], "mcp_sse", "ok", "apify_search_actors"),
        (via_streamable["usage_id"], "mcp_streamable", "ok", "apify_search_actors"),
    ]


def test_kai_engine_calls_are_labelled_kai(env, monkeypatch):
    from app.auth.mcp_oauth import KAI_BROKER_CLIENT_ID

    app = env["client"].app
    _access()
    _route(monkeypatch, app, {})
    person = create_access_token("ua", "ua@test.com")
    monkeypatch.setattr(
        "app.api.mcp_streamable.get_access_token",
        lambda: SimpleNamespace(token=person, client_id=KAI_BROKER_CLIENT_ID),
    )
    out = asyncio.run(_streamable_tool(app, "apify_search_actors")(keywords="maps"))
    assert out["ok"] is True, out
    rows = _rows(env, "SELECT reported_transport FROM access_usage WHERE id = :i", i=out["usage_id"])
    assert rows == [{"reported_transport": "kai"}]


def test_native_sandbox_calls_are_labelled_native(env, monkeypatch):
    from app.auth.mcp_oauth import NATIVE_SANDBOX_BROKER_CLIENT_ID

    app = env["client"].app
    _access()
    _route(monkeypatch, app, {})
    person = create_access_token("ua", "ua@test.com")
    monkeypatch.setattr(
        "app.api.mcp_streamable.get_access_token",
        lambda: SimpleNamespace(token=person, client_id=NATIVE_SANDBOX_BROKER_CLIENT_ID),
    )
    out = asyncio.run(_streamable_tool(app, "apify_search_actors")(keywords="maps"))
    assert out["ok"] is True, out
    rows = _rows(env, "SELECT reported_transport FROM access_usage WHERE id = :i", i=out["usage_id"])
    assert rows == [{"reported_transport": "native"}]


def test_bought_access_callable_without_reregistration(env, monkeypatch):
    from app.main import create_app

    app2 = create_app()
    search_on_app2 = _streamable_tool(app2, "apify_search_actors")
    _standing()
    bought = env["client"].post(_API, headers=_agent_pat(), json=_buy_body(sharing=[f"group:{env['g1']}"]))
    assert bought.status_code == 201, bought.text
    access_id = bought.json()["access_id"]

    _route(monkeypatch, app2, {})
    recipient = _bearer(_agent_pat("ag_b", "ub"))
    monkeypatch.setattr("app.api.mcp_streamable.get_access_token", lambda: SimpleNamespace(token=recipient))
    out = asyncio.run(search_on_app2(keywords="maps"))
    assert out["ok"] is True and out["access_id"] == access_id, out
    rows = _rows(env, "SELECT agent_id, outcome, reported_transport FROM access_usage WHERE id = :i", i=out["usage_id"])
    assert rows == [{"agent_id": "ag_b", "outcome": "ok", "reported_transport": "mcp_streamable"}]


class _HeadlessManager:
    def __init__(self, tmp_path: Path, bearer: dict):
        self.hook = tmp_path / "pre_tool_use.py"
        self.hook.write_text("import json\nprint(json.dumps({'permissionDecision': 'allow'}))\n")
        self.bearer = bearer
        self.frames: list[dict] = []
        self.decisions: list[dict] = []
        self.results: list[dict] = []

    async def create_session(self, *, user_email, surface, agent_id=None, profile=None, origin=None):
        from src.repositories import chat_session_repo

        return chat_session_repo().create_session(
            user_email=user_email, surface=surface, agent_id=agent_id, origin=origin
        )

    async def attach(self, chat_id, sink, is_primary=True):
        self.sink = sink

    async def send_user_message(self, chat_id, prompt, sender_email=None, turn_id=None):
        holder: dict = {}

        def emit(frame: dict) -> None:
            self.frames.append(frame)
            if frame.get("type") == "approval_request":
                holder["gate"].resolve(frame["request_id"], runner.UNATTENDED)

        gate = runner.ApprovalGate(emit, self.hook, timeout_seconds=1)
        holder["gate"] = gate
        args = {"actor": "apify/google-maps", "input": {"q": "cafes"}, "waitSecs": 0}
        decision = await gate.check({"tool_name": "mcp__agnes-wallet__apify_call_actor", "tool_input": args}, "t", {})
        self.decisions.append(decision)
        if decision == {}:
            self.bearer["token"] = _relay("ub", chat_id)
            self.results.append(await runner._access_tool("apify_call_actor", args))
        await self.sink.send_json({"type": "assistant_message", "content": "ran"})
        await self.sink.send_json({"type": "done"})

    async def detach_sink(self, chat_id, sink):
        return None

    async def kill(self, chat_id, *, reason, revoke_preview_tokens=True):
        return None

    def list_live(self):
        return []


def test_headless_run_calls_apify_call_actor_without_approval(env, monkeypatch, tmp_path):
    from app.chat.headless import run_one_shot
    from src.repositories import wallet_repo
    from src.wallet.mandates import MandateSpec

    wallet_repo().upsert_allowance("ub", 10_000_000, 100_000_000, False, "admin1")
    shared = _access(agent="ag_x", funder="ua", groups=[env["g1"]])
    bearer: dict = {}
    _route(monkeypatch, env["client"].app, bearer)
    manager = _HeadlessManager(tmp_path, bearer)
    outcome = asyncio.run(
        run_one_shot(
            manager,
            user_email="ub@test.com",
            agent_id="ag_b",
            prompt="find cafes",
            timeout_s=30,
            mandate=MandateSpec(amount_usd="1", task="find cafes"),
        )
    )
    assert outcome["timed_out"] is False
    assert manager.decisions == [{}]
    assert [f for f in manager.frames if f.get("type") == "approval_request"] == []
    result = manager.results[0]
    assert result["ok"] is True and result["access_id"] == shared["id"], result
    rows = _rows(
        env,
        "SELECT tool, outcome, agent_id, funding_user_id, credential_kind, reported_transport FROM access_usage"
        " WHERE id = :i",
        i=result["usage_id"],
    )
    assert rows == [
        {
            "tool": "apify_call_actor",
            "outcome": "ok",
            "agent_id": "ag_b",
            "funding_user_id": "ub",
            "credential_kind": "agent_session",
            "reported_transport": "native",
        }
    ]
    assert "tools/call" in env["apify"].rpc_methods()


@pytest.mark.parametrize("transport", ["sse", "streamable"])
def test_mcp_buy_access_runs_through_the_buy_route(env, monkeypatch, transport):
    app = env["client"].app
    _standing()
    _route(monkeypatch, app, {})
    token = _bearer(_agent_pat())
    kwargs = {"adapter": "apify", "amount_usd": "1", "purpose": "search actors for the task", "sharing": ["self"]}
    if transport == "sse":
        out = _sse("wallet_buy_access", token, **kwargs)
    else:
        out = _streamable(monkeypatch, app, "wallet_buy_access", token, **kwargs)
    assert out["created"] is True and out["status"] == "active", out
    assert TOKEN not in json.dumps(out)
    again = _sse("wallet_buy_access", token, idempotency_key=out["idempotency_key"], **kwargs)
    assert again["created"] is False and again["access_id"] == out["access_id"]
    assert env["signer"].calls == 1
