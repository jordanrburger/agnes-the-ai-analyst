# ruff: noqa: F811
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.db_pg.test_wallet_mandates import API, env  # noqa: F401

USD = 1_000_000


def _audit_down(monkeypatch):
    from src.wallet import control_audit

    def broken(*_a, **_k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(control_audit, "insert_audit_row", broken)


def _mandate(env):
    from src.repositories import wallet_repo

    return wallet_repo().create_mandate(
        wallet_id=env["wallet"]["id"],
        funding_user_id="owner1",
        agent_id=env["agent_id"],
        task="buy research data",
        amount_atomic=5 * USD,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


def _grant_wallet_on_resync(monkeypatch, user_id):
    from app.auth import access
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    def resync(uid, _email):
        if uid != user_id:
            return False
        group = user_groups_repo().create(name=f"synced-{uid}", created_by="test")
        user_group_members_repo().add_member(uid, group["id"], source="google_sync", added_by="test")
        resource_grants_repo().create(
            group_id=group["id"], resource_type="wallet", resource_id="default", assigned_by="test"
        )
        return True

    monkeypatch.setattr(access, "_maybe_resync_google_groups", resync)


def test_allowance_change_is_rolled_back_when_its_audit_record_fails(env, monkeypatch):
    from src.repositories import wallet_repo

    _audit_down(monkeypatch)
    r = env["client"].put(
        f"{API}/allowances/owner1",
        headers=env["admin"],
        json={"daily_usd": "2", "monthly_usd": "10", "frozen": True, "frozen_reason": "lost laptop"},
    )
    assert r.status_code == 503 and r.json()["detail"]["code"] == "control_audit_failed"
    assert wallet_repo().get_allowance("owner1") is None


def test_mandate_revocations_are_rolled_back_when_their_audit_record_fails(env, monkeypatch):
    from src.repositories import wallet_repo

    mandate = _mandate(env)
    _audit_down(monkeypatch)
    r = env["client"].delete(f"{API}/mandates/{mandate['id']}", headers=env["owner"])
    assert r.status_code == 503 and r.json()["detail"]["code"] == "control_audit_failed"
    r = env["client"].put(
        f"{API}/finance/mandates/{mandate['id']}/revocation", headers=env["admin"], json={"reason": "done"}
    )
    assert r.status_code == 503 and r.json()["detail"]["code"] == "control_audit_failed"
    assert wallet_repo().get_mandate(mandate["id"])["status"] == "active"


def test_listing_every_mandate_resyncs_groups_on_a_miss(env, monkeypatch):
    _mandate(env)
    r = env["client"].get(f"{API}/mandates", headers=env["other"], params={"all": "true"})
    assert r.status_code == 403
    _grant_wallet_on_resync(monkeypatch, "other1")
    r = env["client"].get(f"{API}/mandates", headers=env["other"], params={"all": "true"})
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1


def test_owner_revoke_redirects_a_manager_found_by_group_resync(env, monkeypatch):
    mandate = _mandate(env)
    _grant_wallet_on_resync(monkeypatch, "other1")
    r = env["client"].delete(f"{API}/mandates/{mandate['id']}", headers=env["other"])
    assert r.status_code == 403 and r.json()["detail"]["code"] == "finance_revocation_required"
