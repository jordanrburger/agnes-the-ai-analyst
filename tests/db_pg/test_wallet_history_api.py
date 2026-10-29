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
        expected_mandate_revision=None,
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
        conn.execute(
            sa.text("UPDATE wallet_purchases SET reserved_at = :w WHERE id = :i"), {"w": when, "i": purchase["id"]}
        )


def _token_headers(typ: str, surface: str, agent_id: str | None = None) -> dict:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    extra = {"agent_id": agent_id} if agent_id else None
    token = create_access_token(
        user_id="owner1", email="owner@test.com", token_id=token_id, typ=typ, extra_claims=extra
    )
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


def _bridge_headers(session_id: str, user="owner1", email="owner@test.com") -> dict:
    from tests.helpers.auth import mint_mcp_oauth_token

    token = mint_mcp_oauth_token(user, email, chat_session_id=session_id)
    return {"Authorization": f"Bearer {token}"}


def _chat_headers(session_id: str, user="owner1", email="owner@test.com") -> dict:
    token = create_access_token(
        user_id=user, email=email, extra_claims={"scope": "chat", "chat_session_id": session_id}
    )
    return {"Authorization": f"Bearer {token}"}


def test_mcp_bridge_token_of_an_agent_session_gets_agent_scope(env):
    _buy(env, agent="ag_a")
    _buy(env, agent="ag_b")
    body = env["client"].get(API, headers=_bridge_headers(_session(agent_id="ag_a"))).json()
    assert body["scope"] == {"kind": "agent", "agent_id": "ag_a"}
    assert [p["agent"]["id"] for p in body["purchases"]] == ["ag_a"]
    assert body["totals"]["purchases"] == 1


def test_agent_bound_session_user_dict_gets_agent_scope_whatever_the_scope_mode(env):
    _buy(env, agent="ag_a")
    _buy(env, agent="ag_b")
    body = env["client"].get(API, headers=_chat_headers(_session(agent_id="ag_b"))).json()
    assert body["scope"] == {"kind": "agent", "agent_id": "ag_b"}
    assert [p["agent"]["id"] for p in body["purchases"]] == ["ag_b"]


def test_agent_bound_session_cannot_widen_with_agent_param(env):
    _buy(env, agent="ag_a")
    for headers in (_bridge_headers(_session(agent_id="ag_b")), _chat_headers(_session(agent_id="ag_b"))):
        r = env["client"].get(API, headers=headers, params={"agent": "ag_a"})
        assert r.status_code == 403 and r.json()["detail"]["code"] == "wallet_history_agent_scope"
        same = env["client"].get(API, headers=headers, params={"agent": "ag_b"})
        assert same.status_code == 200 and same.json()["scope"]["kind"] == "agent"


def test_ordinary_chat_and_bridge_session_without_an_agent_keep_person_scope(env):
    _buy(env, agent="ag_a")
    _buy(env, agent="ag_b")
    session = _session(agent_id=None)
    for headers in (_bridge_headers(session), _chat_headers(session)):
        body = env["client"].get(API, headers=headers).json()
        assert body["scope"] == {"kind": "person", "agent_id": None}
        assert body["totals"]["purchases"] == 2


def test_session_of_another_user_is_refused(env):
    other_session = _session(agent_id="ag_a")
    r = env["client"].get(API, headers=_bridge_headers(other_session, user="other1", email="other@test.com"))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "wallet_history_not_available"


def test_agent_param_of_another_users_agent_returns_only_own_purchases(env):
    _buy(env, user="owner1", agent="ag_b")
    body = env["client"].get(API, headers=env["other"], params={"agent": "ag_b"}).json()
    assert body["purchases"] == [] and body["totals"]["purchases"] == 0
    mixed = env["client"].get(API, headers=env["other"], params={"agent": "ag_a"})
    assert mixed.status_code == 200 and mixed.json()["totals"]["purchases"] == 0


def test_agent_param_whitespace_and_case_are_handled_cleanly(env):
    _buy(env, agent="ag_a")
    padded = env["client"].get(API, headers=env["owner"], params={"agent": "  ag_a  "})
    assert padded.status_code == 200 and padded.json()["totals"]["purchases"] == 1
    upper = env["client"].get(API, headers=env["owner"], params={"agent": "AG_A"})
    assert upper.status_code == 200 and upper.json()["purchases"] == []
    uuid_like = env["client"].get(API, headers=env["owner"], params={"agent": str(uuid.uuid4()).upper()})
    assert uuid_like.status_code == 200 and uuid_like.json()["purchases"] == []
    too_long = env["client"].get(API, headers=env["owner"], params={"agent": "a" * 500})
    assert too_long.status_code == 422


def test_garbage_and_foreign_cursors_are_invalid_cursor(env):
    for _ in range(3):
        _buy(env)
    first = env["client"].get(API, headers=env["owner"], params={"limit": 2}).json()
    cursor = first["next_cursor"]
    tampered = cursor[:-4] + ("AAAA" if not cursor.endswith("AAAA") else "BBBB")
    for bad in ("garbage", "!!!", tampered, "a" * 1000):
        r = env["client"].get(API, headers=env["owner"], params={"cursor": bad})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_cursor", bad
    assert env["client"].get(API, headers=env["owner"], params={"cursor": "a" * 2000}).status_code == 422
    foreign = env["client"].get(API, headers=env["other"], params={"cursor": cursor})
    assert foreign.status_code == 422 and foreign.json()["detail"]["code"] == "invalid_cursor"


def test_limit_bounds_are_enforced(env):
    for bad in (0, -1, 201, "x"):
        assert env["client"].get(API, headers=env["owner"], params={"limit": bad}).status_code == 422
    assert env["client"].get(API, headers=env["owner"], params={"limit": 200}).status_code == 200
    assert env["client"].get(API, headers=env["owner"], params={"limit": 1}).status_code == 200


def test_since_after_until_is_refused(env):
    _buy(env)
    now = datetime.now(UTC)
    r = env["client"].get(
        API,
        headers=env["owner"],
        params={"since": now.isoformat(), "until": (now - timedelta(days=1)).isoformat()},
    )
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_query"
    equal = env["client"].get(API, headers=env["owner"], params={"since": now.isoformat(), "until": now.isoformat()})
    assert equal.status_code == 422
    garbage = env["client"].get(API, headers=env["owner"], params={"since": "not-a-date"})
    assert garbage.status_code == 422


def test_huge_purpose_and_merchant_text_never_break_the_response(env):
    row = _buy(env)
    huge = "x" * 20000
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET purpose = :p WHERE id = :i"), {"p": huge, "i": row["id"]})
        conn.execute(sa.text("UPDATE merchants SET display_name = :p"), {"p": huge})
    r = env["client"].get(API, headers=env["owner"])
    assert r.status_code == 200
    item = r.json()["purchases"][0]
    assert item["purchase_id"] == row["id"]
    assert r.json()["untrusted_fields"] == ["merchant.display_name", "merchant.origin", "purpose", "resource_url"]


def test_stack_surface_pat_is_allowed_and_agent_pat_is_refused_with_a_code(env):
    _buy(env)
    allowed = env["client"].get(API, headers=_token_headers("pat", "stack"))
    assert allowed.status_code == 200
    refused = env["client"].get(API, headers=_token_headers("agent_pat", "all", agent_id="ag_a"))
    assert refused.status_code in (401, 403)
    assert refused.json()


def test_settled_purchase_with_failed_delivery_is_paid_but_not_delivered(env):
    row = _buy(env, amount=2 * USD)
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET send_attempts = 1, response_status = 502 WHERE id = :i"),
            {"i": row["id"]},
        )
    item = env["client"].get(API, headers=env["owner"]).json()["purchases"][0]
    assert item["payment_state"] == "settled"
    assert item["delivery_outcome"] == "merchant_error"


def test_settled_purchase_with_no_response_is_paid_but_no_response(env):
    row = _buy(env)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET send_attempts = 3 WHERE id = :i"), {"i": row["id"]})
    item = env["client"].get(API, headers=env["owner"]).json()["purchases"][0]
    assert (item["payment_state"], item["delivery_outcome"]) == ("settled", "no_response")


def test_unresolved_purchase_counts_only_as_outstanding(env):
    _buy(env, amount=4 * USD, settle=False, sign=False)
    _buy(env, agent="ag_b", amount=5 * USD, settle=False, sign=True)
    totals = env["client"].get(API, headers=env["owner"]).json()["totals"]
    assert float(totals["settled_usd"]) == 0.0
    assert float(totals["outstanding_usd"]) == 9.0
    assert totals["outstanding_purchases"] == 2
