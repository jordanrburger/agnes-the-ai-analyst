from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.auth.jwt import create_access_token

API = "/api/v1/wallet"
ADDR = "0x" + "ab" * 20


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

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="other1", email="other@test.com", name="Other")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("owner1", "other1", "analyst1"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
    agent = agents_repo().get_or_create_default("owner1")
    other_agent = agents_repo().get_or_create_default("other1")
    wallet = wallet_repo().create_wallet(ADDR, "base-sepolia", "0x036CbD53842c5426634e7929541eC2318f3dCF7e")
    return {
        "client": client,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
        "other": {"Authorization": f"Bearer {create_access_token('other1', 'other@test.com')}"},
        "agent_id": agent["id"],
        "other_agent_id": other_agent["id"],
        "wallet": wallet,
    }


def _expires(days: int = 7) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def _body(env, **over) -> dict:
    body = {
        "agent_id": env["agent_id"],
        "amount_usd": "5",
        "period": "none",
        "task": "buy research data",
        "expires_at": _expires(),
    }
    body.update(over)
    return body


def _allow(env, user_id="owner1", daily="2", monthly="10", frozen=False):
    return env["client"].put(
        f"{API}/allowances/{user_id}",
        headers=env["admin"],
        json={
            "daily_usd": daily,
            "monthly_usd": monthly,
            "frozen": frozen,
            "frozen_reason": "test" if frozen else None,
        },
    )


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "wallet")


def _pat(user_id, email, *, surface="all", typ="pat", agent_id=None):
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    extra = {"agent_id": agent_id} if agent_id else None
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ=typ, extra_claims=extra)
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        **({"agent_id": agent_id} if agent_id else {"surface": surface}),
    )
    return {"Authorization": f"Bearer {token}"}


def test_allowance_set_and_list(env):
    r = _allow(env)
    assert r.status_code == 200, r.text
    after = r.json()["after"]
    assert after["daily_usd"] == "2" and after["monthly_usd"] == "10" and after["frozen"] is False
    listed = env["client"].get(f"{API}/allowances", headers=env["admin"])
    assert listed.status_code == 200
    assert [(a["user"]["id"], a["user"]["email"], a["user"]["name"]) for a in listed.json()] == [
        ("owner1", "owner@test.com", "Owner")
    ]


def test_allowance_set_by_email_resolves_the_user(env):
    r = _allow(env, user_id="Other@Test.com", daily="3")
    assert r.status_code == 200, r.text
    body = r.json()["after"]
    assert body["user"]["id"] == "other1" and body["user"]["email"] == "other@test.com" and body["daily_usd"] == "3"
    from src.repositories import audit_repo

    rows = audit_repo().query(action_prefix="wallet.allowance.set", limit=10)[0]
    assert any(r.get("resource") == "user:other1" for r in rows)
    assert rows and "Other@Test.com" not in str(rows)


def test_allowance_unknown_email_is_404(env):
    r = _allow(env, user_id="ghost@test.com")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "user_not_found"


def test_allowance_rejects_bad_amounts(env):
    assert _allow(env, daily="-1").status_code == 422
    assert _allow(env, monthly="0.0000001").status_code == 422
    assert _allow(env, daily="abc").status_code == 422


def test_allowance_unknown_user_is_404(env):
    assert _allow(env, user_id="ghost").status_code == 404


def test_allowance_zero_is_allowed(env):
    assert _allow(env, daily="0", monthly="0").status_code == 200


def test_allowance_needs_wallet_grant(env):
    body = {"daily_usd": "1", "monthly_usd": "2", "frozen": False}
    r = env["client"].put(f"{API}/allowances/owner1", headers=env["owner"], json=body)
    assert r.status_code == 403
    assert env["client"].get(f"{API}/allowances", headers=env["owner"]).status_code == 403


def test_wallet_grant_holder_may_set_allowance(env):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="finance", created_by="admin1")
    user_group_members_repo().add_member("other1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id="default", assigned_by="admin1"
    )
    body = {"daily_usd": "1", "monthly_usd": "2", "frozen": True, "frozen_reason": "review"}
    r = env["client"].put(f"{API}/allowances/owner1", headers=env["other"], json=body)
    assert r.status_code == 200, r.text
    assert r.json()["after"]["frozen"] is True


def test_create_mandate_requires_allowance(env, enabled):
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "allowance_missing"


def test_create_mandate_happy_path(env, enabled):
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, per_purchase_cap_usd="1.5"))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["amount_usd"] == "5" and body["per_purchase_cap_usd"] == "1.5"
    assert body["funding_user_id"] == "owner1" and body["status"] == "active"
    assert body["session_id"] is None


def test_create_mandate_switch_off_is_404(env, monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert r.status_code == 404


def test_create_mandate_without_active_wallet_is_409(env, enabled):
    from src.repositories import wallet_repo

    wallet_repo().retire_live_wallet()
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "wallet_not_provisioned"


def test_create_mandate_for_agent_caller_cannot_run_is_403(env, enabled):
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, agent_id=env["other_agent_id"]))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "agent_not_runnable"


def test_create_mandate_unknown_agent_is_403(env, enabled):
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, agent_id="nope"))
    assert r.status_code == 403


@pytest.mark.parametrize(
    "over",
    [
        {"amount_usd": "-1"},
        {"amount_usd": "0"},
        {"amount_usd": "1.0000001"},
        {"per_purchase_cap_usd": "-1"},
        {"per_purchase_cap_usd": "6"},
        {"period": "weekly"},
        {"expires_at": "2020-01-01T00:00:00+00:00"},
        {"task": ""},
        {"task": "x" * 2001},
    ],
)
def test_create_mandate_validation_is_422(env, enabled, over):
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, **over))
    assert r.status_code == 422, r.text


def test_session_must_belong_to_caller(env, enabled):
    _allow(env)
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    mine = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.WEB, agent_id=env["agent_id"]
    )
    theirs = chat_session_repo().create_session(
        user_email="other@test.com", surface=Surface.WEB, agent_id=env["agent_id"]
    )
    wrong_agent = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.WEB, agent_id=env["other_agent_id"]
    )
    c = env["client"]
    ok = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env, session_id=mine.id))
    assert ok.status_code == 201, ok.text
    assert ok.json()["session_id"] == mine.id
    for sid in (theirs.id, wrong_agent.id, "chat_missing"):
        r = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env, session_id=sid))
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["code"] == "session_not_owned"


def test_standing_mandate_conflict_and_expired_flip(env, enabled):
    _allow(env)
    c = env["client"]
    first = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert first.status_code == 201
    second = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "standing_mandate_exists"
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import wallet_repo

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE spending_mandates SET expires_at = :t WHERE id = :i"),
            {"t": datetime.now(UTC) - timedelta(minutes=1), "i": first.json()["id"]},
        )
    third = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert third.status_code == 201, third.text
    assert wallet_repo().get_mandate(first.json()["id"])["status"] == "expired"


def test_list_own_and_all(env, enabled):
    _allow(env)
    _allow(env, user_id="other1")
    c = env["client"]
    mine = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env)).json()
    theirs = c.post(f"{API}/mandates", headers=env["other"], json=_body(env, agent_id=env["other_agent_id"])).json()
    own = c.get(f"{API}/mandates", headers=env["owner"]).json()
    assert [m["id"] for m in own] == [mine["id"]]
    everyone = c.get(f"{API}/mandates", headers=env["admin"], params={"all": "true"}).json()
    assert {m["id"] for m in everyone} == {mine["id"], theirs["id"]}
    assert c.get(f"{API}/mandates", headers=env["owner"], params={"all": "true"}).status_code == 403
    limited = c.get(f"{API}/mandates", headers=env["admin"], params={"all": "true", "limit": 1}).json()
    assert len(limited) == 1


def test_agent_credentials_cannot_create_mandate(env, enabled):
    _allow(env)
    c = env["client"]
    agent_pat = _pat("owner1", "owner@test.com", typ="agent_pat", agent_id=env["agent_id"])
    chat_jwt = {
        "Authorization": "Bearer "
        + create_access_token("owner1", "owner@test.com", extra_claims={"scope": "chat", "chat_session_id": "sess-1"})
    }
    admin_stack_pat = _pat("admin1", "admin@test.com", surface="stack")
    for headers in (agent_pat, chat_jwt, admin_stack_pat):
        r = c.post(f"{API}/mandates", headers=headers, json=_body(env))
        assert r.status_code in (401, 403), r.text
    body = {"daily_usd": "1", "monthly_usd": "2", "frozen": False}
    for headers in (agent_pat, chat_jwt, admin_stack_pat):
        r = c.put(f"{API}/allowances/owner1", headers=headers, json=body)
        assert r.status_code in (401, 403), r.text


def test_full_surface_pat_may_create(env, enabled):
    _allow(env)
    pat = _pat("owner1", "owner@test.com")
    r = env["client"].post(f"{API}/mandates", headers=pat, json=_body(env))
    assert r.status_code == 201, r.text


def test_broker_replay_refuses_mandate_routes(env, enabled):
    _allow(env)
    created = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env)).json()
    chat_headers = {
        "Authorization": "Bearer "
        + create_access_token("owner1", "owner@test.com", extra_claims={"scope": "chat", "chat_session_id": "sess-1"})
    }
    c = env["client"]
    assert c.post(f"{API}/mandates", headers=chat_headers, json=_body(env)).status_code == 403
    assert c.delete(f"{API}/mandates/{created['id']}", headers=chat_headers).status_code == 403


def test_revoke_by_funding_user_and_by_finance_only(env, enabled):
    _allow(env)
    c = env["client"]
    m1 = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env)).json()
    assert c.delete(f"{API}/mandates/{m1['id']}", headers=env["other"]).status_code == 403
    assert c.delete(f"{API}/mandates/{m1['id']}", headers=env["owner"]).status_code == 204
    from src.repositories import wallet_repo

    row = wallet_repo().get_mandate(m1["id"])
    assert row["status"] == "revoked" and row["revoked_by"] == "owner1"
    assert c.delete(f"{API}/mandates/{m1['id']}", headers=env["owner"]).status_code == 204
    m2 = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env)).json()
    assert c.delete(f"{API}/mandates/{m2['id']}", headers=env["admin"]).status_code == 403
    r = c.put(f"{API}/finance/mandates/{m2['id']}/revocation", headers=env["admin"], json={"reason": "r"})
    assert r.status_code == 200
    assert wallet_repo().get_mandate(m2["id"])["revoked_by"] == "admin1"
    assert c.delete(f"{API}/mandates/missing", headers=env["admin"]).status_code == 404


def test_revoke_and_list_work_with_switch_off(env, enabled, monkeypatch):
    _allow(env)
    c = env["client"]
    m = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env)).json()
    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    assert c.get(f"{API}/mandates", headers=env["owner"]).status_code == 200
    assert c.delete(f"{API}/mandates/{m['id']}", headers=env["owner"]).status_code == 204


def test_frozen_allowance_blocks_creation(env, enabled):
    _allow(env, frozen=True)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "allowance_frozen"


def test_inactive_wallet_blocks_creation_under_lock(env, enabled):
    from src.repositories import wallet_repo
    from src.repositories.wallet_pg import WalletNotActive

    _allow(env)
    wallet_repo().set_wallet_status(env["wallet"]["id"], "frozen")
    with pytest.raises(WalletNotActive):
        wallet_repo().create_mandate_exclusive(
            datetime.now(UTC),
            wallet_id=env["wallet"]["id"],
            funding_user_id="owner1",
            agent_id=env["agent_id"],
            task="t",
            amount_atomic=1,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )


@pytest.mark.parametrize("field", ["amount_usd", "per_purchase_cap_usd"])
def test_mandate_amount_upper_bound_is_422(env, enabled, field):
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, **{field: "10000000000000"}))
    assert r.status_code == 422, r.text


def test_allowance_amount_upper_bound_is_422(env):
    assert _allow(env, daily="10000000000000").status_code == 422
    assert _allow(env, monthly="1000000.01").status_code == 422
    assert _allow(env, daily="1000000", monthly="1000000").status_code == 200


def test_mutation_audit_rows_carry_grant_params(env, enabled):
    _allow(env, daily="2", monthly="10")
    c = env["client"]
    m = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env, per_purchase_cap_usd="1.5")).json()
    c.delete(f"{API}/mandates/{m['id']}", headers=env["owner"])
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(limit=200)
    by_action = {}
    for r in entries:
        by_action.setdefault(r["action"], []).append(r)
    for action in ("wallet.allowance.set", "wallet.mandate.create", "wallet.mandate.revoke"):
        assert len(by_action[action]) == 1, action

    def params(row):
        raw = row["params"]
        return json.loads(raw) if isinstance(raw, str) else raw

    allowance = params(by_action["wallet.allowance.set"][0])
    assert allowance["before"] is None and allowance["reason"] is None
    assert allowance["after"]["daily_usd"] == "2" and allowance["after"]["monthly_usd"] == "10"
    assert allowance["after"]["frozen"] is False and allowance["after"]["set_by"] == "admin1"
    created = params(by_action["wallet.mandate.create"][0])
    assert created["mandate_id"] == m["id"] and created["agent_id"] == env["agent_id"]
    assert created["amount_usd"] == "5" and created["per_purchase_cap_usd"] == "1.5"
    assert created["period"] == "none" and "expires_at" in created and "task" not in created
    revoked = params(by_action["wallet.mandate.revoke"][0])
    assert revoked["before"]["status"] == "active" and revoked["after"]["status"] == "revoked"
    assert revoked["after"]["revoked_by"] == "owner1" and revoked["reason"] is None


def test_mandate_audit_params_carry_no_task(env, enabled):
    _allow(env)
    c = env["client"]
    m = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env, task="secret-task-text")).json()
    c.get(f"{API}/mandates", headers=env["owner"])
    c.delete(f"{API}/mandates/{m['id']}", headers=env["owner"])
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(limit=200)
    rows = [r for r in entries if str(r.get("action", "")).startswith("wallet.")]
    assert {r["action"] for r in rows} >= {
        "wallet.allowance.set",
        "wallet.mandate.create",
        "wallet.mandate.read",
        "wallet.mandate.revoke",
    }
    assert "secret-task-text" not in str(rows)


def test_duckdb_backend_answers_typed_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {token}"}
    r = client.put(
        f"{API}/allowances/admin1", headers=headers, json={"daily_usd": "1", "monthly_usd": "1", "frozen": False}
    )
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"


@pytest.fixture
def vault(monkeypatch):
    from cryptography.fernet import Fernet

    from app.secrets_vault import _reset_ephemeral_key_for_tests

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def test_key_rotation_expires_mandates_and_regrant_binds_new_wallet(env, enabled, vault):
    from src.repositories import wallet_repo

    _allow(env)
    c = env["client"]
    old = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert old.status_code == 201, old.text
    assert c.delete("/api/admin/wallet/key", headers=env["admin"]).status_code == 204
    put = c.put("/api/admin/wallet/key", headers=env["admin"], json={"private_key": "0x" + "22" * 32})
    assert put.status_code == 200, put.text
    assert wallet_repo().get_mandate(old.json()["id"])["status"] == "expired"
    fresh = c.post(f"{API}/mandates", headers=env["owner"], json=_body(env))
    assert fresh.status_code == 201, fresh.text
    live = wallet_repo().get_active_wallet()
    assert wallet_repo().get_mandate(fresh.json()["id"])["wallet_id"] == live["id"] != env["wallet"]["id"]
    found = wallet_repo().find_active_mandate(env["agent_id"], None, "owner1", datetime.now(UTC))
    assert found["id"] == fresh.json()["id"]


def test_key_delete_and_set_keeps_a_frozen_wallet_frozen(env, vault):
    from src.repositories import wallet_repo

    c = env["client"]
    assert c.post(f"{API}/freeze", headers=env["admin"], json={"reason": "test"}).status_code == 200
    assert c.delete("/api/admin/wallet/key", headers=env["admin"]).status_code == 204
    put = c.put("/api/admin/wallet/key", headers=env["admin"], json={"private_key": "0x" + "22" * 32})
    assert put.status_code == 200, put.text
    assert wallet_repo().get_active_wallet()["status"] == "frozen"


def test_mandate_task_of_2000_characters_is_accepted(env, enabled):
    _allow(env)
    r = env["client"].post(f"{API}/mandates", headers=env["owner"], json=_body(env, task="x" * 2000))
    assert r.status_code == 201, r.text
