from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from src.wallet.limits import ReservationSettings

API = "/api/v1/wallet/my/purchases"
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USD = 1_000_000
SETTINGS = ReservationSettings(duplicate_window_s=0, max_purchase_atomic=10 * USD, reserved_lease_s=60)


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, _admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )

    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid, email in (("owner1", "owner@test.com"), ("other1", "other@test.com")):
        users_repo().create(id=uid, email=email, name=uid)
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agents_repo().create(id="ag_a", owner_user_id="owner1", name="A", slug="a")
    agents_repo().create(id="ag_b", owner_user_id="owner1", name="B", slug="b")
    agents_repo().create(id="ag_narrow", owner_user_id="owner1", name="N", slug="n", tables_mode="selected")
    repo = wallet_repo()
    wallet = repo.create_wallet(ADDR, "base-sepolia", ASSET)
    merchant, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "ag_a")
    mandates = {}
    for user, agent in (("owner1", "ag_a"), ("owner1", "ag_b"), ("owner1", "ag_narrow"), ("other1", "ag_a")):
        repo.upsert_allowance(user, 100 * USD, 1000 * USD, False, "admin1")
        mandates[(user, agent)] = repo.create_mandate(
            wallet_id=wallet["id"],
            funding_user_id=user,
            agent_id=agent,
            session_id=None,
            task="research",
            amount_atomic=500 * USD,
            period="none",
            per_purchase_cap_atomic=None,
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )
    return {
        "client": client,
        "repo": repo,
        "wallet": wallet,
        "merchant": merchant,
        "mandates": mandates,
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
        "other": {"Authorization": f"Bearer {create_access_token('other1', 'other@test.com')}"},
    }


def _buy(env, user="owner1", agent="ag_a", amount=USD, settle=True, sign=True, url="https://m.example/data?key=SECRET"):
    row, _ = env["repo"].reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandates"][(user, agent)]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id=user,
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        fields={
            "method": "GET",
            "url": url,
            "request_sha256": uuid.uuid4().hex,
            "purpose": "p",
            "agent_id": agent,
            "session_id": "s1",
            "turn_id": "t1",
        },
        now=datetime.now(UTC),
        settings=SETTINGS,
    )
    now = datetime.now(UTC)
    if sign:
        env["repo"].mark_signed(
            row["id"], ADDR, {"sig": "0x00"}, "0x" + uuid.uuid4().hex, now + timedelta(minutes=5), now=now
        )
    if sign and settle:
        env["repo"].mark_settled(row["id"], uuid.uuid4().hex, "0x" + uuid.uuid4().hex, 100)
    return row


def _backdate(env, purchase, when):
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET reserved_at = :w WHERE id = :i"), {"w": when, "i": purchase["id"]})


def _token_headers(typ: str, surface: str, agent_id: str | None = None) -> dict:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    extra = {"agent_id": agent_id} if agent_id else None
    token = create_access_token(user_id="owner1", email="owner@test.com", token_id=token_id, typ=typ, extra_claims=extra)
    access_token_repo().create(
        id=token_id,
        user_id="owner1",
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
        surface=surface,
    )
    return {"Authorization": f"Bearer {token}"}


def _session(agent_id=None) -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.API, agent_id=agent_id).id


def test_person_sees_only_own_purchases_with_safe_fields(env):
    _buy(env)
    _buy(env, user="other1")
    body = env["client"].get(API, headers=env["owner"]).json()
    assert body["scope"] == {"kind": "person", "agent_id": None}
    assert len(body["purchases"]) == 1
    item = body["purchases"][0]
    assert item["resource_url"] == "https://m.example/data"
    assert "SECRET" not in str(body)
    assert item["payment_state"] == "settled"
    assert item["delivery_outcome"] == "not_sent"
    assert item["merchant"]["untrusted"] is True
    assert float(body["totals"]["settled_usd"]) == 1.0
    assert "tx_hash" not in item and "request_sha256" not in item
    assert env["client"].get(API, headers=env["other"]).json()["totals"]["purchases"] == 1


def test_totals_separate_settled_from_outstanding_and_match_filters(env):
    _buy(env, amount=2 * USD)
    _buy(env, amount=3 * USD, settle=False, sign=True)
    body = env["client"].get(API, headers=env["owner"]).json()
    assert body["totals"]["purchases"] == 2
    assert float(body["totals"]["settled_usd"]) == 2.0
    assert float(body["totals"]["outstanding_usd"]) == 3.0
    assert body["totals"]["outstanding_purchases"] == 1
    only = env["client"].get(API, headers=env["owner"], params={"status": "settled"}).json()
    assert only["totals"]["purchases"] == 1
    assert float(only["totals"]["outstanding_usd"]) == 0.0
    assert [p["payment_state"] for p in only["purchases"]] == ["settled"]


def test_agent_filter_since_until(env):
    first = _buy(env, agent="ag_a")
    _buy(env, agent="ag_b")
    _backdate(env, first, datetime.now(UTC) - timedelta(days=10))
    by_agent = env["client"].get(API, headers=env["owner"], params={"agent": "ag_b"}).json()
    assert [p["agent"]["id"] for p in by_agent["purchases"]] == ["ag_b"]
    since = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    recent = env["client"].get(API, headers=env["owner"], params={"since": since}).json()
    assert recent["totals"]["purchases"] == 1
    until = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    old = env["client"].get(API, headers=env["owner"], params={"until": until}).json()
    assert old["totals"]["purchases"] == 1


def test_history_survives_revoked_mandate(env):
    _buy(env)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE spending_mandates SET status = 'revoked'"))
    assert env["client"].get(API, headers=env["owner"]).json()["totals"]["purchases"] == 1


def test_cursor_pages_and_is_bound_to_filters(env):
    for _ in range(3):
        _buy(env)
    first = env["client"].get(API, headers=env["owner"], params={"limit": 2}).json()
    assert len(first["purchases"]) == 2 and not first["last_page"]
    assert first["totals"]["purchases"] == 3
    second = env["client"].get(API, headers=env["owner"], params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert len(second["purchases"]) == 1 and second["last_page"]
    seen = {p["purchase_id"] for p in first["purchases"] + second["purchases"]}
    assert len(seen) == 3
    changed = env["client"].get(
        API, headers=env["owner"], params={"limit": 2, "cursor": first["next_cursor"], "status": "settled"}
    )
    assert changed.status_code == 422 and changed.json()["detail"]["code"] == "invalid_cursor"
    other_user = env["client"].get(API, headers=env["other"], params={"limit": 2, "cursor": first["next_cursor"]})
    assert other_user.status_code == 422


def test_agent_pat_is_refused(env):
    _buy(env)
    r = env["client"].get(API, headers=_token_headers("agent_pat", "all", agent_id="ag_a"))
    assert r.status_code == 401
    assert "not valid on this surface" in str(r.json())


def test_agent_pat_request_state_is_refused_by_the_scope_resolver():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.wallet_history import resolve_history_scope

    request = SimpleNamespace(state=SimpleNamespace(token_payload={"typ": "agent_pat", "agent_id": "ag_a"}))
    with pytest.raises(HTTPException) as exc:
        resolve_history_scope(request, {"id": "owner1", "email": "owner@test.com"})
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "wallet_history_agent_token"


def test_stack_surface_user_pat_reads_own_history(env):
    _buy(env)
    r = env["client"].get(API, headers=_token_headers("pat", "stack"))
    assert r.status_code == 200 and r.json()["scope"]["kind"] == "person"


def test_ordinary_chat_sandbox_reads_session_owners_history(env):
    from app.api.broker import _mint_identity_jwt

    _buy(env)
    _buy(env, agent="ag_b")
    session = _session(agent_id=None)
    headers = {"Authorization": f"Bearer {_mint_identity_jwt(session)}"}
    body = env["client"].get(API, headers=headers).json()
    assert body["scope"]["kind"] == "person"
    assert body["totals"]["purchases"] == 2


def test_restricted_agent_run_sees_only_that_agent(env):
    from app.api.broker import _mint_identity_jwt

    _buy(env, agent="ag_narrow")
    _buy(env, agent="ag_a")
    session = _session(agent_id="ag_narrow")
    headers = {"Authorization": f"Bearer {_mint_identity_jwt(session)}"}
    body = env["client"].get(API, headers=headers).json()
    assert body["scope"] == {"kind": "agent", "agent_id": "ag_narrow"}
    assert [p["agent"]["id"] for p in body["purchases"]] == ["ag_narrow"]
    assert body["totals"]["purchases"] == 1
    wider = env["client"].get(API, headers=headers, params={"agent": "ag_a"})
    assert wider.status_code == 403 and wider.json()["detail"]["code"] == "wallet_history_agent_scope"


def test_wallet_disabled_is_a_clean_404(env, monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    r = env["client"].get(API, headers=env["owner"])
    assert r.status_code == 404 and r.json()["detail"]["kind"] == "wallet_disabled"


def test_anonymous_is_refused(env):
    assert env["client"].get(API).status_code in (401, 403)
