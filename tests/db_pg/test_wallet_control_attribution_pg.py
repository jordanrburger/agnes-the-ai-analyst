from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.auth.jwt import create_access_token

API = "/api/v1/wallet"
ADDR = "0x" + "ab" * 20
USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
PAY_TO = "0x" + "cd" * 20


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.repositories import users_repo, wallet_repo

    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    users_repo().create(id="boss1", email="boss@test.com", name="Boss")
    repo = wallet_repo()
    wallet = repo.create_wallet(ADDR, "base-sepolia", USDC)
    return {
        "client": client,
        "repo": repo,
        "wallet": wallet,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
    }


def _mandate(env, funding_user_id="owner1"):
    return env["repo"].create_mandate(
        wallet_id=env["wallet"]["id"],
        funding_user_id=funding_user_id,
        agent_id="a1",
        session_id=None,
        task="secret task text",
        amount_atomic=5_000_000,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


def _audit(action):
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix=action, limit=50)
    rows = [r for r in entries if r["action"] == action]
    decoded = [json.loads(r["params"]) if isinstance(r["params"], str) else r["params"] for r in rows]
    return [p for p in decoded if "before" in p]


def test_freeze_records_who_when_why_with_before_after(env):
    repo = env["repo"]
    before, after, changed = repo.transition_live_wallet("active", "frozen", by="boss1", reason="incident 42")

    assert changed is True
    assert before["status"] == "active" and before["status_changed_by"] is None
    assert after["status"] == "frozen"
    assert after["status_changed_by"] == "boss1"
    assert after["status_reason"] == "incident 42"
    assert after["status_changed_at"] is not None

    again_before, again_after, again = repo.transition_live_wallet("active", "frozen", by="boss1", reason="x")
    assert again is False
    assert again_before["status"] == "frozen" and again_after is None

    _, unfrozen, changed = repo.transition_live_wallet("frozen", "active", by="owner1", reason=None)
    assert changed is True
    assert unfrozen["status_changed_by"] == "owner1" and unfrozen["status_reason"] is None


def test_transition_without_live_wallet(env):
    env["repo"].retire_live_wallet()
    assert env["repo"].transition_live_wallet("active", "frozen", by="boss1", reason=None) == (None, None, False)


def test_allowance_freeze_then_unfreeze_clears_reason(env):
    repo = env["repo"]
    before, created = repo.upsert_allowance("owner1", 100, 1000, False, "boss1")
    assert before is None and created["frozen_by"] is None

    before, frozen = repo.upsert_allowance("owner1", 100, 1000, True, "boss1", frozen_reason="lost laptop")
    assert before["frozen"] is False
    assert frozen["frozen"] is True
    assert (frozen["frozen_by"], frozen["frozen_reason"]) == ("boss1", "lost laptop")
    assert frozen["frozen_at"] is not None

    _, still = repo.upsert_allowance("owner1", 200, 1000, True, "owner1")
    assert (still["frozen_by"], still["frozen_reason"], still["frozen_at"]) == (
        "boss1",
        "lost laptop",
        frozen["frozen_at"],
    )

    before, thawed = repo.upsert_allowance("owner1", 200, 1000, False, "boss1")
    assert before["frozen_reason"] == "lost laptop"
    assert (thawed["frozen_by"], thawed["frozen_at"], thawed["frozen_reason"]) == (None, None, None)


def test_list_allowances_names_setter_and_freezer(env):
    from src.repositories import users_repo

    env["repo"].upsert_allowance("owner1", 100, 1000, True, "boss1", frozen_reason="r")
    users_repo().create(id="gone1", email="gone@test.com", name="Gone")
    env["repo"].upsert_allowance("boss1", 100, 1000, False, "ghost1")

    rows = {r["user_id"]: r for r in env["repo"].list_allowances()}
    owner = rows["owner1"]
    assert (owner["set_by_email"], owner["set_by_name"], owner["set_by_exists"]) == ("boss@test.com", "Boss", True)
    assert (owner["frozen_by_email"], owner["frozen_by_name"], owner["frozen_by_exists"]) == (
        "boss@test.com",
        "Boss",
        True,
    )
    boss = rows["boss1"]
    assert (boss["set_by_email"], boss["set_by_name"], boss["set_by_exists"]) == (None, None, False)
    assert boss["frozen_by_exists"] is False


def test_mandate_revoke_returns_before_after_reason(env):
    mandate = _mandate(env)
    before, after = env["repo"].revoke_mandate(mandate["id"], "boss1", "task finished")

    assert before["status"] == "active" and before["revoked_at"] is None
    assert after["status"] == "revoked"
    assert (after["revoked_by"], after["revoke_reason"]) == ("boss1", "task finished")
    assert after["revoked_at"] is not None
    assert env["repo"].revoke_mandate(mandate["id"], "boss1") is None
    assert env["repo"].revoke_mandate("missing", "boss1") is None


def test_merchant_update_returns_before_after(env):
    merchant, _ = env["repo"].upsert_merchant("https://m.example.com", PAY_TO, "base-sepolia", "a1")
    before, after = env["repo"].update_merchant(merchant["id"], "blocked", "scam", None, None, by="boss1")

    assert before["status"] == "observed" and before["status_changed_by"] is None
    assert after["status"] == "blocked" and after["status_reason"] == "scam"
    assert after["status_changed_by"] == "boss1" and after["status_changed_at"] is not None

    _, same = env["repo"].update_merchant(merchant["id"], "blocked", "still scam", None, None, by="owner1")
    assert same["status_changed_by"] == "boss1" and same["status_changed_at"] == after["status_changed_at"]
    assert env["repo"].update_merchant("missing", "blocked", "x", None, None, by="boss1") is None


def test_resume_scan_returns_before_after(env):
    from src.repositories.wallet_pg import NoticeDraft

    repo = env["repo"]
    wallet_id = env["wallet"]["id"]
    assert repo.resume_scan(wallet_id) is None
    repo.halt_scan(wallet_id, "reorg", NoticeDraft("k1", "wallet.scan_halted", {}, {}))

    before, after = repo.resume_scan(wallet_id)

    assert before["scan_halted_reason"] == "reorg"
    assert after["scan_halted_reason"] is None


def test_api_controls_audit_before_after(env):
    c = env["client"]
    wallet_id = env["wallet"]["id"]
    assert c.post(f"{API}/freeze", headers=env["admin"], json={"reason": "incident"}).status_code == 200
    assert c.post(f"{API}/unfreeze", headers=env["admin"]).status_code == 200
    freeze = _audit("wallet.freeze")[0]
    assert freeze["before"]["status"] == "active" and freeze["after"]["status"] == "frozen"
    assert freeze["after"]["status_changed_by"] == "admin1" and freeze["reason"] == "incident"
    assert _audit("wallet.unfreeze")[0]["after"]["status"] == "active"

    r = c.put(
        f"{API}/allowances/owner1",
        headers=env["admin"],
        json={"daily_usd": "2", "monthly_usd": "10", "frozen": True, "frozen_reason": "audit check"},
    )
    assert r.status_code == 200
    allowance = _audit("wallet.allowance.set")[0]
    assert allowance["before"] is None
    assert allowance["after"]["daily_usd"] == "2" and allowance["after"]["frozen"] is True
    assert allowance["after"]["frozen_by"] == "admin1"

    merchant, _ = env["repo"].upsert_merchant("https://m.example.com", PAY_TO, "base-sepolia", "a1")
    r = c.patch(f"{API}/merchants/{merchant['id']}", headers=env["admin"], json={"status": "blocked", "reason": "scam"})
    assert r.status_code == 200
    blocked = _audit("wallet.merchant.update")[0]
    assert blocked["before"]["status"] == "observed" and blocked["after"]["status"] == "blocked"
    assert blocked["reason"] == "scam"

    from src.repositories.wallet_pg import NoticeDraft

    env["repo"].halt_scan(wallet_id, "reorg", NoticeDraft("k1", "wallet.scan_halted", {}, {}))
    assert c.post(f"{API}/resume-scan", headers=env["admin"], json={"reason": "checked"}).status_code == 200
    resumed = _audit("wallet.scan.resume")[0]
    assert resumed["before"]["scan_halted_reason"] == "reorg" and resumed["after"]["scan_halted_reason"] is None


def test_owner_revoke_keeps_delete_with_optional_reason(env):
    c = env["client"]
    mandate = _mandate(env)
    r = c.delete(f"{API}/mandates/{mandate['id']}", headers=env["owner"], params={"reason": "no longer needed"})
    assert r.status_code == 204
    assert env["repo"].get_mandate(mandate["id"])["revoke_reason"] == "no longer needed"
    assert c.delete(f"{API}/mandates/{mandate['id']}", headers=env["owner"]).status_code == 204
    rows = _audit("wallet.mandate.revoke")
    assert len(rows) == 1
    assert rows[0]["before"]["status"] == "active" and rows[0]["after"]["status"] == "revoked"
    assert rows[0]["after"]["revoked_by"] == "owner1" and rows[0]["reason"] == "no longer needed"
    assert "secret task text" not in json.dumps(rows)

    plain = _mandate(env)
    assert c.delete(f"{API}/mandates/{plain['id']}", headers=env["owner"]).status_code == 204
    assert env["repo"].get_mandate(plain["id"])["revoke_reason"] is None


def test_allowance_before_is_authoritative_for_concurrent_creates(env):
    import threading

    import sqlalchemy as sa

    from tests._wait import wait_until

    repo = env["repo"]
    seen: dict = {}
    with repo._engine.connect() as conn:
        tx = conn.begin()
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('wallet_allowance:' || 'owner1'))"))
        conn.execute(
            sa.text(
                "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, frozen, set_by)"
                " VALUES ('a-first', 'owner1', 7, 70, FALSE, 'boss1')"
            )
        )
        worker = threading.Thread(
            target=lambda: seen.update(result=repo.upsert_allowance("owner1", 1, 10, False, "admin1"))
        )
        worker.start()

        def worker_waits_on_the_lock() -> bool:
            with repo._engine.connect() as probe:
                return bool(
                    probe.execute(
                        sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
                    ).scalar_one()
                )

        wait_until(worker_waits_on_the_lock, timeout=10)
        tx.commit()
    worker.join(10)

    before, after = seen["result"]
    assert before is not None and before["daily_atomic"] == 7
    assert after["daily_atomic"] == 1
