from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from eth_account import Account
from starlette.requests import Request

from app.auth.jwt import create_access_token
from tests.wallet.fake_chain import FakeChain
from tests.wallet.fake_merchant import MERCHANT_ORIGIN, FakeMerchant

USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"


class NoIntent:
    def __call__(self, *args, **kwargs):
        return None


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid, email in (
        ("owner1", "owner@test.com"),
        ("caller_c", "caller@test.com"),
        ("owner_a", "owner-a@test.com"),
        ("owner_p", "owner-p@test.com"),
    ):
        users_repo().create(id=uid, email=email, name=uid)
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="ag_buyer", owner_user_id="owner1", name="Buyer", slug="buyer")
    agents_repo().create(id="ag_a", owner_user_id="owner_a", name="Analyst", slug="analyst")
    agents_repo().create(id="ag_p", owner_user_id="owner_p", name="Payment", slug="payment")
    for agent_id in ("ag_a", "ag_p"):
        resource_grants_repo().create(everyone, "agent", agent_id, assigned_by="test")
    account = Account.create()
    wallet_repo().create_wallet(account.address, "base-sepolia", USDC)
    for uid in ("owner1", "caller_c"):
        wallet_repo().upsert_allowance(uid, 2_000_000, 10_000_000, False, "admin1")
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
    merchant = FakeMerchant()
    chain = FakeChain()

    def service():
        from src.wallet.service import WalletService
        from src.wallet.signer import OperatingSigner

        return WalletService(
            http_client_factory=merchant.client,
            chain=chain,
            signer=OperatingSigner(account.key.hex()),
            manifest_fetcher=merchant.fetch_manifest,
            intent_check=NoIntent(),
            turn_reader=lambda session_id: None,
        )

    monkeypatch.setattr("app.api.wallet_purchases.wallet_service", service)
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: None)
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email",
        lambda user, subject, text, html_body: True,
    )
    return {"client": client, "engine": pg_engine, "admin": {"Authorization": f"Bearer {admin_token}"}}


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pat(
    agent_id: str | None = "ag_buyer",
    *,
    sub: str = "owner1",
    email: str = "owner@test.com",
    expires_at: datetime | None = None,
) -> tuple[str, str]:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=sub,
        email=email,
        token_id=token_id,
        typ="agent_pat" if agent_id else "pat",
        omit_exp=True,
        extra_claims={"agent_id": agent_id} if agent_id else None,
    )
    access_token_repo().create(
        id=token_id,
        user_id=sub,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=expires_at,
        **({"agent_id": agent_id} if agent_id else {}),
    )
    return token, token_id


def _standing(user_id: str, agent_id: str, amount: str = "1") -> dict:
    from src.repositories import users_repo
    from src.wallet.mandates import MandateSpec, create_mandate_for

    return create_mandate_for(
        users_repo().get_by_id(user_id),
        MandateSpec(amount_usd=amount, task="buy one dataset"),
        agent_id,
        None,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


def _body(**over) -> dict:
    body = {
        "url": f"{MERCHANT_ORIGIN}/data?n={uuid.uuid4().hex}",
        "method": "GET",
        "headers": {"accept": "application/json"},
        "max_amount_usd": "1",
        "purpose": "buy a dataset",
        "expected_deliverable": "json data",
        "idempotency_key": uuid.uuid4().hex,
    }
    body.update(over)
    return body


def _purchase_rows(env) -> list[dict]:
    with env["engine"].connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text("SELECT * FROM wallet_purchases")).all()]


def test_agent_pat_buys_against_the_standing_mandate(env):
    mandate = _standing("owner1", "ag_buyer")
    token, _ = _pat()
    r = env["client"].post("/api/v1/wallet/purchases", headers=_headers(token), json=_body())
    assert r.status_code == 200, r.text
    assert r.json()["paid"] is True and r.json()["delivered"] is True
    row = _purchase_rows(env)[0]
    assert row["agent_id"] == "ag_buyer" and row["funding_user_id"] == "owner1"
    assert row["session_id"] is None and row["turn_id"] is None
    assert row["mandate_id"] == mandate["id"]
    status = env["client"].get("/api/v1/wallet/status", headers=_headers(token))
    assert status.status_code == 200, status.text
    assert status.json()["mandate_id"] == mandate["id"]
    assert status.json()["remaining_usd"] == "0.75"


def test_agent_pat_funds_from_the_agents_owner_not_the_token_subject(env):
    _standing("owner1", "ag_buyer")
    token, _ = _pat(sub="caller_c", email="caller@test.com")
    r = env["client"].post("/api/v1/wallet/purchases", headers=_headers(token), json=_body())
    assert r.status_code == 200, r.text
    assert _purchase_rows(env)[0]["funding_user_id"] == "owner1"


def test_agent_pat_ignores_session_bound_mandates(env):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, users_repo
    from src.wallet.mandates import MandateSpec, create_mandate_for

    session_id = (
        chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.API, agent_id="ag_buyer").id
    )
    create_mandate_for(
        users_repo().get_by_id("owner1"),
        MandateSpec(amount_usd="1", task="session task"),
        "ag_buyer",
        session_id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    token, _ = _pat()
    r = env["client"].post("/api/v1/wallet/purchases", headers=_headers(token), json=_body())
    assert r.status_code == 402
    assert r.json()["error"] == "no_active_mandate"


def test_revoked_and_expired_agent_pats_are_refused(env):
    from src.repositories import access_token_repo

    _standing("owner1", "ag_buyer")
    revoked, revoked_id = _pat()
    access_token_repo().revoke(revoked_id)
    expired, _ = _pat(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    for token in (revoked, expired):
        assert env["client"].post("/api/v1/wallet/purchases", headers=_headers(token), json=_body()).status_code == 401
        assert env["client"].get("/api/v1/wallet/status", headers=_headers(token)).status_code == 401
    assert _purchase_rows(env) == []


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/v1/wallet/mandates"),
        ("GET", "/api/v1/wallet/allowances"),
        ("GET", "/api/v1/wallet/finance/purchases"),
        ("GET", "/api/v1/wallet/overview"),
        ("POST", "/api/v1/wallet/freeze"),
        ("GET", "/api/admin/server-config"),
    ],
)
def test_agent_pat_is_refused_off_the_two_routes(env, method, path):
    token, _ = _pat()
    r = env["client"].request(method, path, headers=_headers(token))
    assert r.status_code == 401, r.text


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/api/v1/wallet/purchasesX"),
        ("POST", "/api/v1/wallet/purchases/"),
        ("GET", "/api/v1/wallet/purchases"),
        ("POST", "/api/v1/wallet/status"),
        ("GET", "/api/v1/wallet/status/x"),
        ("GET", "/api/v1/wallet/mandates"),
    ],
)
def test_resolver_admits_only_the_exact_method_and_path(env, method, path):
    from app.auth.pat_resolver import resolve_token_to_user

    token, _ = _pat()
    request = Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})
    user, reason = resolve_token_to_user(None, token, request)
    assert user is None and reason == "agent_pat_wrong_surface"


@pytest.mark.parametrize("method,path", [("POST", "/api/v1/wallet/purchases"), ("GET", "/api/v1/wallet/status")])
def test_resolver_admits_the_two_wallet_routes(env, method, path):
    from app.auth.pat_resolver import resolve_token_to_user

    token, _ = _pat()
    request = Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})
    user, reason = resolve_token_to_user(None, token, request)
    assert reason is None and user["id"] == "owner1"


def test_refusal_tells_a_person_only_an_agent_can_buy(env):
    for method, path, kw in (
        ("POST", "/api/v1/wallet/purchases", {"json": _body()}),
        ("GET", "/api/v1/wallet/status", {}),
    ):
        r = env["client"].request(method, path, headers=env["admin"], **kw)
        assert r.status_code == 403, (path, r.text)
        detail = r.json()["detail"]
        assert detail["code"] == "wallet_requires_agent"
        assert "agent token" in detail["message"] and "/agents" in detail["message"]
        assert "chat" in detail["message"]


def test_user_pat_and_browser_session_cannot_buy(env):
    _standing("owner1", "ag_buyer")
    user_pat, _ = _pat(agent_id=None)
    for headers in (_headers(user_pat), env["admin"]):
        r = env["client"].post("/api/v1/wallet/purchases", headers=headers, json=_body())
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["code"] == "wallet_requires_agent"
        s = env["client"].get("/api/v1/wallet/status", headers=headers)
        assert s.status_code == 403 and s.json()["detail"]["code"] == "wallet_requires_agent"
    assert _purchase_rows(env) == []


def test_system_agent_pat_is_refused(env):
    from app.auth.system_users import ensure_memory_curator_user
    from src.repositories import agents_repo

    curator = ensure_memory_curator_user()
    agents_repo().create(id="ag_curator", owner_user_id=curator["id"], name="Curator", slug="curator-x")
    token, _ = _pat("ag_curator", sub="admin1", email="admin@test.com")
    r = env["client"].post("/api/v1/wallet/purchases", headers=_headers(token), json=_body())
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "wallet_system_agent"
    s = env["client"].get("/api/v1/wallet/status", headers=_headers(token))
    assert s.status_code == 403 and s.json()["detail"]["code"] == "wallet_system_agent"
    assert _purchase_rows(env) == []


def _delegated_child(caller_email: str, parent_agent: str, child_agent: str) -> tuple[str, str]:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    parent = chat_session_repo().create_session(user_email=caller_email, surface=Surface.API, agent_id=parent_agent)
    child = chat_session_repo().create_session(
        user_email=caller_email,
        surface=Surface.API,
        agent_id=child_agent,
        delegation_depth=parent.delegation_depth + 1,
    )
    return parent.id, child.id


def _broker_headers(session_id: str) -> dict:
    from app.api.broker import _mint_identity_jwt

    return _headers(_mint_identity_jwt(session_id))


def test_delegated_payment_agent_pays_from_the_callers_mandate_on_it(env):
    _standing("caller_c", "ag_a", amount="2")
    on_p = _standing("caller_c", "ag_p")
    _parent, child = _delegated_child("caller@test.com", "ag_a", "ag_p")
    r = env["client"].post("/api/v1/wallet/purchases", headers=_broker_headers(child), json=_body())
    assert r.status_code == 200, r.text
    row = _purchase_rows(env)[0]
    assert row["agent_id"] == "ag_p"
    assert row["funding_user_id"] == "caller_c"
    assert row["session_id"] == child
    assert row["mandate_id"] == on_p["id"]


def test_delegated_payment_agent_without_a_mandate_on_it_is_refused(env):
    from src.repositories import wallet_repo

    _standing("caller_c", "ag_a", amount="2")
    for owner, agent in (("owner_p", "ag_p"), ("owner_a", "ag_a")):
        wallet_repo().upsert_allowance(owner, 2_000_000, 10_000_000, False, "admin1")
        _standing(owner, agent)
    _parent, child = _delegated_child("caller@test.com", "ag_a", "ag_p")
    r = env["client"].post("/api/v1/wallet/purchases", headers=_broker_headers(child), json=_body())
    assert r.status_code == 402, r.text
    assert r.json()["error"] == "no_active_mandate"
    assert _purchase_rows(env) == []


@pytest.mark.parametrize("change", ["deactivated", "deleted"])
def test_agent_pat_of_an_inactive_or_deleted_owner_is_refused(env, change):
    from src.repositories import users_repo

    _standing("owner1", "ag_buyer")
    token, _ = _pat(sub="caller_c", email="caller@test.com")
    if change == "deactivated":
        users_repo().update("owner1", active=False)
    else:
        users_repo().delete("owner1")
    r = env["client"].post("/api/v1/wallet/purchases", headers=_headers(token), json=_body())
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "wallet_requires_agent"
    assert _purchase_rows(env) == []


def test_in_run_purchase_of_a_deactivated_funding_user_is_refused(env):
    from src.repositories import users_repo

    _standing("caller_c", "ag_a", amount="2")
    _standing("caller_c", "ag_p")
    _parent, child = _delegated_child("caller@test.com", "ag_a", "ag_p")
    users_repo().update("caller_c", active=False)
    r = env["client"].post("/api/v1/wallet/purchases", headers=_broker_headers(child), json=_body())
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "wallet_requires_agent"
    assert _purchase_rows(env) == []
