from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
import sqlalchemy as sa
from eth_account import Account
from starlette.requests import Request

from app.auth.jwt import create_access_token
from tests.db_pg.test_wallet_access_purchase_pg import TOKEN, AccessMerchant, CountingSigner
from tests.wallet.fake_apify import FakeApify
from tests.wallet.fake_chain import FakeChain

_API = "/api/v1/wallet/access"


class NoIntent:
    def __call__(self, *args, **kwargs):
        return None


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from cryptography.fernet import Fernet

    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )
    from src.wallet.networks import BASE

    reset_rate_buckets_for_tests()
    for uid in ("ua", "ub", "ud"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("ua", "ub", "ud"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    g1 = user_groups_repo().create(name="g1")["id"]
    g2 = user_groups_repo().create(name="g2")["id"]
    for uid in ("ua", "ub"):
        user_group_members_repo().add_member(uid, g1, source="admin")
    user_group_members_repo().add_member("ud", g2, source="admin")
    agents_repo().create(id="ag_x", owner_user_id="ua", name="X", slug="x")
    agents_repo().create(id="ag_b", owner_user_id="ub", name="B", slug="b")
    account = Account.create()
    wallet_repo().create_wallet(account.address, "base", BASE.usdc)
    wallet_repo().upsert_allowance("ua", 10_000_000, 100_000_000, False, "admin1")
    state = {"switch": True}
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet" and state["switch"])
    merchant = AccessMerchant(asset=BASE.usdc, network=BASE.caip2, chain_id=BASE.chain_id)
    signer = CountingSigner(account)

    def service():
        from src.wallet.service import WalletService

        return WalletService(
            http_client_factory=merchant.client,
            chain=FakeChain(chain_id_value=BASE.chain_id),
            signer=signer,
            manifest_fetcher=lambda origin: None,
            intent_check=NoIntent(),
            turn_reader=lambda session_id: None,
        )

    apify = FakeApify(token=TOKEN)
    monkeypatch.setattr("app.api.wallet_purchases.wallet_service", service)
    monkeypatch.setattr("src.wallet.access_network._default_inner", lambda: httpx2.ASGITransport(app=apify))
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: None)
    yield {
        "client": client,
        "engine": pg_engine,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "g1": g1,
        "g2": g2,
        "state": state,
        "signer": signer,
        "apify": apify,
    }
    reset_rate_buckets_for_tests()


def _person(uid: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(uid, f'{uid}@test.com')}"}


def _agent_pat(agent_id: str = "ag_x", sub: str = "ua") -> dict:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=sub,
        email=f"{sub}@test.com",
        token_id=token_id,
        typ="agent_pat",
        omit_exp=True,
        extra_claims={"agent_id": agent_id},
    )
    access_token_repo().create(
        id=token_id,
        user_id=sub,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=None,
        agent_id=agent_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _standing(user_id: str = "ua", agent_id: str = "ag_x") -> dict:
    from src.repositories import users_repo
    from src.wallet.mandates import MandateSpec, create_mandate_for

    return create_mandate_for(
        users_repo().get_by_id(user_id),
        MandateSpec(amount_usd="5", task="buy apify access"),
        agent_id,
        None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


def _access(agent: str = "ag_x", funder: str = "ua", *, everyone: bool = False, groups=(), token: str = TOKEN):
    from src.repositories import wallet_access_repo

    repo = wallet_access_repo()
    cred, _ = repo.open_operation(
        adapter="apify",
        buying_agent_id=agent,
        manager_user_id=funder,
        idempotency_key=uuid.uuid4().hex,
        fingerprint="f",
        amount_atomic=1_000_000,
        share_everyone=everyone,
        group_ids=list(groups),
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    assert repo.store_credential(cred["id"], cred["operation_token"], token)
    assert repo.activate_credential(cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=10), None)
    from src.wallet.access_provision import sync_projection

    sync_projection(cred["access_id"])
    return repo.get_access(cred["access_id"])


def _buy_body(**over) -> dict:
    body = {
        "adapter": "apify",
        "amount_usd": "1",
        "purpose": "search actors for the task",
        "sharing": ["self"],
        "idempotency_key": uuid.uuid4().hex,
    }
    body.update(over)
    return body


def _rows(env, sql: str, **params) -> list[dict]:
    with env["engine"].connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text(sql), params).all()]


def _audit(env, action: str) -> list[dict]:
    rows = _rows(env, "SELECT * FROM audit_log WHERE action = :a", a=action)
    for row in rows:
        if isinstance(row["params"], str):
            row["params"] = json.loads(row["params"])
    return rows


def test_buy_requires_agent_and_switch(env):
    _standing()
    env["state"]["switch"] = False
    off = env["client"].post(_API, headers=_agent_pat(), json=_buy_body())
    assert off.status_code == 404, off.text
    env["state"]["switch"] = True
    person = env["client"].post(_API, headers=_person("ua"), json=_buy_body())
    assert person.status_code == 403, person.text
    assert person.json()["detail"]["code"] == "wallet_requires_agent"
    assert _rows(env, "SELECT id FROM purchased_access") == []


def test_buy_201_then_200_replay(env):
    _standing()
    body = _buy_body()
    first = env["client"].post(_API, headers=_agent_pat(), json=body)
    assert first.status_code == 201, first.text
    view = first.json()
    assert view["status"] == "active" and view["adapter"] == "apify" and view["is_manager"] is True
    again = env["client"].post(_API, headers=_agent_pat(), json=body)
    assert again.status_code == 200, again.text
    assert again.json()["access_id"] == view["access_id"]
    assert env["signer"].calls == 1
    audit = _audit(env, "wallet.access.buy")
    assert len(audit) == 2
    assert {row["params"]["access_id"] for row in audit} == {view["access_id"]}
    assert [row["params"]["created"] for row in audit] == [True, False]


def test_buy_quote_returns_terms_and_creates_nothing(env):
    _standing()
    r = env["client"].post(_API, headers=_agent_pat(), json=_buy_body(quote_only=True))
    assert r.status_code == 200, r.text
    assert r.json()["quoted"] is True and r.json()["amount_usd"] == "1"
    assert _rows(env, "SELECT id FROM purchased_access") == []


def test_buy_refusal_is_402_with_code(env):
    r = env["client"].post(_API, headers=_agent_pat(), json=_buy_body())
    assert r.status_code == 402, r.text
    assert r.json()["error"] == "no_active_mandate"
    bad = env["client"].post(_API, headers=_agent_pat(), json=_buy_body(sharing=["nobody"]))
    assert bad.status_code == 402
    assert bad.json()["error"] == "invalid_sharing"


def test_buy_response_never_contains_token(env):
    _standing()
    r = env["client"].post(_API, headers=_agent_pat(), json=_buy_body())
    assert r.status_code == 201, r.text
    access_id = r.json()["access_id"]
    seen = [
        r.text,
        env["client"].get(_API, headers=_agent_pat()).text,
        env["client"].get(f"{_API}/{access_id}", headers=_agent_pat()).text,
        json.dumps([row["params"] for row in _audit(env, "wallet.access.buy")]),
    ]
    for text in seen:
        assert TOKEN not in text


def test_list_shows_shared_and_owned_only(env):
    own = _access()
    shared = _access(groups=[env["g1"]])
    other = _access(agent="ag_b", funder="ud")
    ids = lambda r: {a["access_id"] for a in r.json()["accesses"]}
    listed_b = env["client"].get(_API, headers=_person("ub"))
    assert listed_b.status_code == 200, listed_b.text
    assert ids(listed_b) == {shared["id"]}
    assert ids(env["client"].get(_API, headers=_person("ua"))) == {own["id"], shared["id"]}
    assert ids(env["client"].get(_API, headers=_person("ud"))) == {other["id"]}
    assert ids(env["client"].get(_API, headers=_person("ub"), params={"adapter": "apify"})) == {shared["id"]}
    assert env["client"].get(f"{_API}/{own['id']}", headers=_person("ub")).status_code == 404
    detail = env["client"].get(f"{_API}/{shared['id']}", headers=_person("ub"))
    assert detail.status_code == 200 and detail.json()["is_manager"] is False
    unknown = env["client"].get(_API, headers=_person("ub"), params={"adapter": "nope"})
    assert unknown.status_code == 422 and unknown.json()["error"] == "access_adapter_unknown"


def test_share_by_agent_for_funding_user(env):
    access = _access()
    r = env["client"].put(
        f"{_API}/{access['id']}/sharing", headers=_agent_pat(), json={"sharing": [f"group:{env['g1']}"]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["sharing"]["group_ids"] == [env["g1"]]
    audit = _audit(env, "wallet.access.share")
    assert len(audit) == 1 and audit[0]["params"]["access_id"] == access["id"]
    assert audit[0]["params"]["group_ids"] == [env["g1"]]
    beyond = env["client"].put(
        f"{_API}/{access['id']}/sharing", headers=_agent_pat(), json={"sharing": [f"group:{env['g2']}"]}
    )
    assert beyond.status_code == 403 and beyond.json()["error"] == "sharing_beyond_reach"
    invalid = env["client"].put(f"{_API}/{access['id']}/sharing", headers=_agent_pat(), json={"sharing": ["nobody"]})
    assert invalid.status_code == 422 and invalid.json()["error"] == "invalid_sharing"


def test_agent_pat_of_owner_cannot_manage_other_funding_users_access(env):
    access = _access(agent="ag_x", funder="ub")
    headers = _agent_pat("ag_x", "ua")
    share = env["client"].put(f"{_API}/{access['id']}/sharing", headers=headers, json={"sharing": ["everyone"]})
    assert share.status_code == 404, share.text
    assert env["client"].get(f"{_API}/{access['id']}/usage", headers=headers).status_code == 404
    assert env["client"].get(f"{_API}/{access['id']}", headers=headers).status_code == 404
    from src.repositories import wallet_access_repo

    assert wallet_access_repo().get_access(access["id"])["share_everyone"] is False


def test_share_by_recipient_forbidden(env):
    shared = _access(groups=[env["g1"]])
    r = env["client"].put(f"{_API}/{shared['id']}/sharing", headers=_person("ub"), json={"sharing": ["everyone"]})
    assert r.status_code == 403, r.text
    assert r.json()["error"] == "not_access_manager"


def test_usage_for_manager_and_finance_only(env):
    shared = _access(groups=[env["g1"]])
    call = env["client"].post(
        f"{_API}/tools/apify_search_actors/call", headers=_person("ub"), json={"arguments": {"keywords": "maps"}}
    )
    assert call.status_code == 200, call.text
    mine = env["client"].get(f"{_API}/{shared['id']}/usage", headers=_person("ua"), params={"group_by": "user"})
    assert mine.status_code == 200, mine.text
    body = mine.json()
    assert body["access_id"] == shared["id"] and body["group_by"] == "user"
    assert [(row["key"], row["total"], row["ok"]) for row in body["rows"]] == [("ub", 1, 1)]
    assert env["client"].get(f"{_API}/{shared['id']}/usage", headers=_person("ub")).status_code == 403
    finance = env["client"].get(f"{_API}/{shared['id']}/usage", headers=env["admin"], params={"group_by": "tool"})
    assert finance.status_code == 200, finance.text
    assert finance.json()["rows"][0]["key"] == "apify_search_actors"


@pytest.mark.parametrize(
    "code,status",
    [
        ("access_tool_unknown", 404),
        ("no_purchased_access", 404),
        ("access_not_found", 404),
        ("invalid_arguments", 422),
        ("access_revoked", 403),
        ("access_expired", 403),
        ("access_not_active", 403),
        ("access_not_shared_with_you", 403),
        ("connection_not_in_scope", 403),
        ("caller_unresolved", 403),
        ("rate_limited", 429),
        ("credential_unavailable", 503),
        ("upstream_error", 502),
        ("destination_refused", 502),
        ("response_too_large", 502),
        ("timeout", 504),
    ],
)
def test_call_route_maps_executor_codes_to_status(env, monkeypatch, code, status):
    from src.wallet.access_executor import AccessCallResult

    async def fake(tool, arguments, caller, **kwargs):
        return AccessCallResult(
            ok=False, access_id="acc", usage_id="use", text="", data=None, truncated=False, error=code
        )

    monkeypatch.setattr("app.api.wallet_access.execute", fake)
    r = env["client"].post(f"{_API}/tools/apify_search_actors/call", headers=_person("ua"), json={"arguments": {}})
    assert r.status_code == status, r.text
    assert r.json()["error"] == code
    if code == "rate_limited":
        assert r.headers["retry-after"] == "60"
    audit = _audit(env, "wallet.access.call")
    assert len(audit) == 1 and audit[0]["params"]["error"] == code


def test_call_works_with_wallet_switch_off(env):
    env["state"]["switch"] = False
    access = _access()
    r = env["client"].post(
        f"{_API}/tools/apify_search_actors/call",
        headers=_person("ua"),
        json={"arguments": {"keywords": "maps"}, "access_id": access["id"]},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] is True and out["access_id"] == access["id"] and out["usage_id"]
    assert out["result"]["text"] and out["truncated"] is False
    assert TOKEN not in r.text
    audit = _audit(env, "wallet.access.call")
    assert audit[0]["params"]["usage_id"] == out["usage_id"] and audit[0]["params"]["tool"] == "apify_search_actors"
    assert "maps" not in json.dumps(audit[0]["params"])


def test_credential_kind_server_derived_transport_self_reported(env):
    _access()
    r = env["client"].post(
        f"{_API}/tools/apify_search_actors/call",
        headers={**_person("ua"), "X-Agnes-Transport": "mcp_sse"},
        json={"arguments": {"keywords": "maps"}},
    )
    assert r.status_code == 200, r.text
    row = _rows(
        env, "SELECT credential_kind, reported_transport FROM access_usage WHERE id = :i", i=r.json()["usage_id"]
    )
    assert row == [{"credential_kind": "person_session", "reported_transport": "mcp_sse"}]
    spoof = env["client"].post(
        f"{_API}/tools/apify_search_actors/call",
        headers={**_agent_pat(), "X-Agnes-Transport": "x" * 200},
        json={"arguments": {"keywords": "maps"}},
    )
    assert spoof.status_code == 200, spoof.text
    row = _rows(
        env, "SELECT credential_kind, reported_transport FROM access_usage WHERE id = :i", i=spoof.json()["usage_id"]
    )
    assert row == [{"credential_kind": "agent_pat", "reported_transport": None}]


@pytest.mark.parametrize(
    "method,path,admitted",
    [
        ("POST", "/api/v1/wallet/access", True),
        ("GET", "/api/v1/wallet/access", True),
        ("GET", "/api/v1/wallet/access/x", True),
        ("PUT", "/api/v1/wallet/access/x/sharing", True),
        ("GET", "/api/v1/wallet/access/x/usage", True),
        ("POST", "/api/v1/wallet/access/tools/apify_search_actors/call", True),
        ("PUT", "/api/v1/wallet/access/x/y/sharing", False),
        ("GET", "/api/v1/wallet/access/x/", False),
        ("POST", "/api/v1/wallet/access/", False),
        ("DELETE", "/api/v1/wallet/access/x", False),
        ("POST", "/api/v1/wallet/access/x", False),
        ("GET", "/api/v1/wallet/access/x/sharing", False),
        ("PUT", "/api/v1/wallet/access/x/usage", False),
        ("GET", "/api/v1/wallet/access/tools/t/call", False),
        ("POST", "/api/v1/wallet/access/tools/t/call/", False),
        ("POST", "/api/v1/wallet/access/tools/a/b/call", False),
        ("GET", "/api/v1/wallet/accessX", False),
    ],
)
def test_agent_pat_patterns_exact(env, method, path, admitted):
    from app.auth.pat_resolver import resolve_token_to_user

    token = _agent_pat()["Authorization"].removeprefix("Bearer ")
    request = Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})
    user, reason = resolve_token_to_user(None, token, request)
    if admitted:
        assert reason is None and user["id"] == "ua"
    else:
        assert user is None and reason == "agent_pat_wrong_surface"


def test_duckdb_backend_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {admin_token}"}
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
    for method, path, kw in (
        ("POST", _API, {"json": _buy_body()}),
        ("GET", _API, {}),
        ("GET", f"{_API}/x", {}),
        ("PUT", f"{_API}/x/sharing", {"json": {"sharing": ["self"]}}),
        ("GET", f"{_API}/x/usage", {}),
        ("POST", f"{_API}/tools/apify_search_actors/call", {"json": {"arguments": {"keywords": "a"}}}),
    ):
        r = client.request(method, path, headers=headers, **kw)
        assert r.status_code == 501, (path, r.text)
        assert r.json()["error"] == "requires_postgres_backend"


def test_agents_picker_lists_usable_purchased_access(env):
    shared = _access(groups=[env["g1"]])
    listed = env["client"].get(_API, headers=_person("ub")).json()["accesses"]
    usable = [a for a in listed if a["status"] == "active"]
    assert [a["mcp_source_id"] for a in usable] == [shared["mcp_source_id"]]
    r = env["client"].put(
        "/api/v1/agents/ag_b",
        json={"connections_mode": "selected", "connections": [usable[0]["mcp_source_id"]]},
        headers=_person("ub"),
    )
    assert r.status_code == 200, r.text
    from src.repositories import agents_repo

    scope = {(row["item_type"], row["item_id"]) for row in agents_repo().get_scope("ag_b")}
    assert ("connection", shared["mcp_source_id"]) in scope


def test_buy_renewal_of_unreachable_access_is_access_not_found(env):
    theirs = _access()
    shared = _access(groups=[env["g1"]])
    headers = _agent_pat("ag_b", "ub")
    unknown = env["client"].post(_API, headers=headers, json=_buy_body(renew_access_id="no-such-access"))
    hidden = env["client"].post(_API, headers=headers, json=_buy_body(renew_access_id=theirs["id"]))
    assert unknown.status_code == hidden.status_code == 402
    assert unknown.json() == hidden.json() == {"error": "access_not_found"}
    visible = env["client"].post(_API, headers=headers, json=_buy_body(renew_access_id=shared["id"]))
    assert visible.status_code == 402 and visible.json()["error"] == "not_access_manager"


def test_view_names_the_mutating_tools(env):
    access = _access()
    view = env["client"].get(f"{_API}/{access['id']}", headers=_person("ua")).json()
    assert view["mutating_tools"] == ["apify_call_actor"]
    assert set(view["mutating_tools"]) <= set(view["tools"])


def _count_statements(fn) -> int:
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    seen: list[str] = []

    def listener(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(Engine, "before_cursor_execute", listener)
    try:
        fn()
    finally:
        event.remove(Engine, "before_cursor_execute", listener)
    return len(seen)


def test_list_is_bounded_newest_first_and_batched(env):
    created = [_access(groups=[env["g1"]]) for _ in range(3)]
    get = lambda: env["client"].get(_API, headers=_person("ub"), params={"limit": 50})
    few = _count_statements(get)
    created += [_access(groups=[env["g1"]]) for _ in range(9)]
    created += [_access(agent="ag_b", funder="ud") for _ in range(3)]
    many = _count_statements(get)
    assert many == few
    newest = [a["id"] for a in reversed(created) if a["manager_user_id"] == "ua"]
    page = env["client"].get(_API, headers=_person("ub"), params={"limit": 5})
    assert page.status_code == 200, page.text
    assert [a["access_id"] for a in page.json()["accesses"]] == newest[:5]
    assert page.json()["next_offset"] == 5
    last = env["client"].get(_API, headers=_person("ub"), params={"limit": 5, "offset": 10}).json()
    assert [a["access_id"] for a in last["accesses"]] == newest[10:]
    assert last["next_offset"] is None
    assert env["client"].get(_API, headers=_person("ub"), params={"limit": 201}).status_code == 422


def test_path_params_are_bounded(env):
    long = "x" * 65
    assert env["client"].get(f"{_API}/{long}", headers=_person("ua")).status_code == 422
    call = env["client"].post(f"{_API}/tools/{long}/call", headers=_person("ua"), json={"arguments": {}})
    assert call.status_code == 422


def test_share_checks_authority_before_syntax(env):
    shared = _access(groups=[env["g1"]])
    r = env["client"].put(f"{_API}/{shared['id']}/sharing", headers=_person("ub"), json={"sharing": ["nobody"]})
    assert r.status_code == 403 and r.json()["error"] == "not_access_manager"


def test_unexpected_buy_failure_is_audited(env, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr("app.api.wallet_access.buy_access", boom)
    r = env["client"].post(_API, headers=_agent_pat(), json=_buy_body())
    assert r.status_code == 503
    assert r.json() == {"error": "purchase_failed", "request_id": r.headers["x-request-id"]}
    audit = _audit(env, "wallet.access.buy")
    assert [row["params"]["refusal"] for row in audit] == ["purchase_failed"]
    assert "secret detail" not in json.dumps(audit[0]["params"])


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/API/v1/wallet/access"),
        ("PUT", "/api/v1/wallet/access/a%2Fb/sharing"),
        ("GET", "/api/v1/wallet/access/.."),
        ("GET", "/api/v1/wallet/access/%2E%2E"),
    ],
)
def test_agent_pat_routing_never_reaches_another_route(env, method, path):
    r = env["client"].request(method, path, headers=_agent_pat(), json={"sharing": ["self"]})
    assert r.status_code in (401, 404, 405), r.text
    if r.status_code == 404 and r.headers.get("content-type", "").startswith("application/json"):
        body = r.json()
        assert body.get("error") in (None, "access_not_found") or body.get("detail") == "Not Found"
