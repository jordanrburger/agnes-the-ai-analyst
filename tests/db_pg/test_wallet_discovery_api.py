from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from eth_account import Account

from app.auth.jwt import create_access_token
from src.wallet.networks import BASE, BASE_SEPOLIA

PAY_TO = "0x52E29e0d2Aa49bfBfC548C0A9F2196F4aa51f3ea"
SYNCED_AT = datetime(2026, 10, 3, 11, 0, tzinfo=UTC)


def _usdc(network: str) -> str:
    return BASE.usdc if network == BASE.caip2 else BASE_SEPOLIA.usdc


def _item(resource: str, description: str, amount: str, network: str = BASE_SEPOLIA.caip2) -> dict:
    return {
        "resource": resource,
        "type": "http",
        "accepts": [
            {"scheme": "exact", "network": network, "amount": amount, "asset": _usdc(network), "payTo": PAY_TO}
        ],
        "description": description,
        "extensions": {"bazaar": {"info": {"input": {"method": "GET"}}}},
    }


CATALOG = [
    _item("https://weather.example/now", "Weather now", "2000"),
    _item("https://weather.example/forecast", "Weather forecast", "500000"),
    _item("https://stocks.example/quote", "Stock quote", "1000"),
    _item("https://mainnet.example/weather", "Weather on mainnet", "100", network="eip155:8453"),
]


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    user_group_members_repo().add_member("owner1", everyone, source="system_seed")
    agents_repo().create(id="ag_buyer", owner_user_id="owner1", name="Buyer", slug="buyer")
    from src.repositories import wallet_repo
    from src.wallet.catalog import catalog_rows

    repo = wallet_repo()
    repo.upsert_x402_services([row for item in CATALOG for row in catalog_rows(item)], SYNCED_AT)
    repo.finish_x402_sync(SYNCED_AT, SYNCED_AT)
    return {"client": client, "admin": {"Authorization": f"Bearer {admin_token}"}}


def _with_wallet() -> None:
    from src.repositories import wallet_repo

    wallet_repo().create_wallet(Account.create().address, "base-sepolia", BASE_SEPOLIA.usdc)


def _agent_pat() -> dict:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id="owner1",
        email="owner@test.com",
        token_id=token_id,
        typ="agent_pat",
        omit_exp=True,
        extra_claims={"agent_id": "ag_buyer"},
    )
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id="ag_buyer",
    )
    return {"Authorization": f"Bearer {token}"}


def test_person_discovers_services_on_the_wallet_network(env):
    _with_wallet()
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"], params={"query": "weather"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["network"] == BASE_SEPOLIA.caip2
    assert body["catalog_synced_at"] == SYNCED_AT.isoformat()
    assert [s["resource"] for s in body["services"]] == [
        "https://weather.example/now",
        "https://weather.example/forecast",
    ]
    first = body["services"][0]
    assert first == {
        "resource": "https://weather.example/now",
        "description": "Weather now",
        "method": "GET",
        "price_usd": "0.002",
        "pay_to": PAY_TO,
        "network": BASE_SEPOLIA.caip2,
        "scheme": "exact",
    }


def test_without_a_wallet_uses_the_configured_network(env):
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"])
    assert r.status_code == 200, r.text
    assert r.json()["network"] == BASE_SEPOLIA.caip2
    assert len(r.json()["services"]) == 3


def test_a_frozen_wallet_network_wins_over_the_setting(env, monkeypatch):
    from src.repositories import wallet_repo

    monkeypatch.setattr(
        "app.api.wallet_purchases.get_value",
        lambda section, key, default=None: "base-sepolia" if key == "network" else default,
    )
    wallet_repo().create_wallet(Account.create().address, "base", BASE.usdc)
    _, wallet, changed = wallet_repo().transition_live_wallet("active", "frozen")
    assert changed and wallet["network"] == "base"
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"])
    assert r.status_code == 200, r.text
    assert r.json()["network"] == BASE.caip2
    assert [s["resource"] for s in r.json()["services"]] == ["https://mainnet.example/weather"]


def test_max_price_and_limit(env):
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"], params={"max_price_usd": "0.1", "limit": 1})
    assert r.status_code == 200, r.text
    assert [s["resource"] for s in r.json()["services"]] == ["https://stocks.example/quote"]


@pytest.mark.parametrize("params", [{"max_price_usd": "cheap"}, {"max_price_usd": "-1"}, {"limit": 0}])
def test_bad_parameters_are_422(env, params):
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"], params=params)
    assert r.status_code == 422, r.text


def test_query_over_ten_words_is_422(env):
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"], params={"query": " ".join(["w"] * 11)})
    assert r.status_code == 422, r.text
    assert r.json()["error"] == "invalid_request"
    assert "at most 10 search words" in r.text
    ok = env["client"].get("/api/v1/wallet/services", headers=env["admin"], params={"query": " ".join(["w"] * 10)})
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize(
    ("wallet_on", "status", "body"),
    [
        (
            True,
            503,
            {
                "error": "discovery_unavailable",
                "detail": "catalog not synced yet",
                "request_id": "wallet-discovery",
            },
        ),
        (False, 404, {"error": "wallet_disabled", "detail": "the wallet is switched off on this instance"}),
    ],
)
def test_unsynced_catalog_refusal(env, pg_engine, monkeypatch, wallet_on, status, body):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet" and wallet_on)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM x402_catalog_sync"))
    r = env["client"].get("/api/v1/wallet/services", headers={**env["admin"], "x-request-id": "wallet-discovery"})
    assert r.status_code == status
    assert r.headers["x-request-id"] == "wallet-discovery"
    assert r.json() == body


def test_request_path_never_reads_the_catalog(env, monkeypatch):
    def no_client():
        raise AssertionError("network call on the request path")

    monkeypatch.setattr("src.wallet.catalog._client", no_client)
    r = env["client"].get("/api/v1/wallet/services", headers=env["admin"], params={"query": "weather"})
    assert r.status_code == 200, r.text


def test_agent_pat_may_discover(env):
    r = env["client"].get("/api/v1/wallet/services", headers=_agent_pat(), params={"query": "stock"})
    assert r.status_code == 200, r.text
    assert [s["resource"] for s in r.json()["services"]] == ["https://stocks.example/quote"]


def test_agent_pat_is_admitted_only_for_get(env):
    from starlette.requests import Request

    from app.auth.pat_resolver import resolve_token_to_user

    token = _agent_pat()["Authorization"].split(" ", 1)[1]
    for method, path, ok in (
        ("GET", "/api/v1/wallet/services", True),
        ("POST", "/api/v1/wallet/services", False),
        ("GET", "/api/v1/wallet/services/x", False),
    ):
        request = Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})
        _user, reason = resolve_token_to_user(None, token, request)
        assert (reason is None) is ok, (method, path, reason)


def test_agent_chat_session_may_discover(env):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.API, agent_id="ag_buyer")
    token = create_access_token(
        "owner1", "owner@test.com", extra_claims={"scope": "chat", "chat_session_id": session.id}
    )
    r = env["client"].get("/api/v1/wallet/services", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text


def test_discover_is_audited_as_a_read(env):
    from src.audit_posture import READ_POSTURE

    assert READ_POSTURE["GET /api/v1/wallet/services"] == "wallet.discover.read"


def test_unauthenticated_is_refused(env):
    assert env["client"].get("/api/v1/wallet/services").status_code == 401
