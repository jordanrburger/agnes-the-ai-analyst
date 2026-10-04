# ruff: noqa: F811
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from tests.db_pg.test_wallet_finance import (  # noqa: F401
    ADDR,
    API,
    USD,
    _halt,
    _reserve,
    _settled_purchase,
    _sign,
    chain,
    env,
)


def _topup(env, amount, *, occurred_at=None):
    group = uuid.uuid4().hex
    with env["repo"]._engine.begin() as conn:
        for account, value in ((f"wallet:{env['wallet']['id']}", amount), ("external:topup", -amount)):
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, kind, occurred_at,"
                    " time_basis) VALUES (:i, :g, :a, :m, 'topup', :o, 'chain')"
                ),
                {"i": uuid.uuid4().hex, "g": group, "a": account, "m": value, "o": occurred_at or datetime.now(UTC)},
            )


def _reader(env):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    group = user_groups_repo().create(name="controllers", created_by="admin1")
    user_group_members_repo().add_member("reader1", group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(
        group_id=group["id"], resource_type="wallet", resource_id="finance-read", assigned_by="admin1"
    )
    from app.auth.jwt import create_access_token

    return {"Authorization": f"Bearer {create_access_token('reader1', 'reader@test.com')}"}


def test_overview_current_block_is_one_snapshot(env, chain, monkeypatch):
    from src.repositories import wallet_finance_repo

    _topup(env, 20 * USD)
    _settled_purchase(env, amount=3 * USD)
    _sign(env, _reserve(env, amount=2 * USD))
    _reserve(env, amount=1 * USD)
    repo = wallet_finance_repo()
    calls = []
    real = type(repo).finance_snapshot

    def spy(self, wallet_id, now):
        calls.append(wallet_id)
        return real(self, wallet_id, now)

    monkeypatch.setattr(type(repo), "finance_snapshot", spy)
    r = env["client"].get(f"{API}/overview", headers=env["fin"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert calls == [env["wallet"]["id"]]
    current = body["current"]
    assert current["ledger_balance_usd"] == "17"
    assert current["pending_usd"] == "3" and current["pending_count"] == 2
    assert current["signed_pending_usd"] == "2" and current["signed_count"] == 1
    assert current["available_usd"] == "14"
    assert current["as_of"]
    assert body["settled_month_usd"] == "3"
    assert body["period_basis"] == "reservation_date" and body["timezone"] == "UTC"
    assert body["asset"] == "USDC" and body["funds"] == "test" and body["chain_id"] == 84532
    assert body["last_deposit"]["amount_usd"] == "20"
    for gone in ("outstanding_usd", "balance_usd", "scan_cursor_block", "scan_halted_reason"):
        assert gone not in body


def test_overview_chain_has_own_observation_time(env, chain):
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["chain"]["balance_usd"] == "42" and body["chain"]["error"] is None
    observed = datetime.fromisoformat(body["chain"]["observed_at"])
    assert abs(observed - datetime.now(UTC)) < timedelta(minutes=1)


def test_overview_unknown_chain_keeps_ledger_figures(env, chain):
    _topup(env, 5 * USD)
    chain.unavailable = True
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["chain"] == {"balance_usd": None, "error": "chain_unavailable", "observed_at": None}
    assert body["current"]["ledger_balance_usd"] == "5" and body["current"]["available_usd"] == "5"
    assert not [a for a in body["attention"] if a["kind"] == "low_balance"]


def test_overview_no_journal_available_null(env, chain):
    _reserve(env, amount=1 * USD)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["current"]["ledger_balance_usd"] is None
    assert body["current"]["available_usd"] is None
    assert body["current"]["pending_usd"] == "1"
    assert body["last_deposit"] is None


def test_overview_reader_cannot_control(env, chain):
    reader = _reader(env)
    r = env["client"].get(f"{API}/overview", headers=reader)
    assert r.status_code == 200, r.text
    assert r.json()["can_control"] is False
    assert env["client"].get(f"{API}/overview", headers=env["fin"]).json()["can_control"] is True
    assert env["client"].get(f"{API}/overview", headers=env["admin"]).json()["can_control"] is True
    assert env["client"].post(f"{API}/freeze", headers=reader, json={"reason": "x"}).status_code == 403
    assert env["client"].get(f"{API}/overview", headers=env["owner"]).status_code == 403


def test_overview_attention_live_conditions(env, chain, monkeypatch):
    from app import instance_config

    real = instance_config.get_value

    def fake(*keys, default=None):
        if keys == ("wallet", "low_balance_usd"):
            return "100"
        return real(*keys, default=default)

    monkeypatch.setattr("app.api.wallet_finance.get_value", fake)
    _halt(env)
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    kinds = [a["kind"] for a in body["attention"]]
    assert kinds == ["reconciliation_halted", "low_balance"]
    assert all(a["source"] == "live" for a in body["attention"])
    assert body["attention"][0]["key"] == f"reconciliation_halted:wallet:{env['wallet']['id']}"
    assert body["reconciliation"]["status"] == "halted"
    assert body["reconciliation"]["halted_reason"]
    assert body["low_balance_threshold_usd"] == "100"


def test_overview_status_change_is_attributed(env, chain):
    env["repo"].transition_live_wallet("active", "frozen", by="fin1", reason="audit")
    body = env["client"].get(f"{API}/overview", headers=env["fin"]).json()
    assert body["status"] == "frozen"
    assert body["status_changed_by"] == {"id": "fin1", "name": "Fin", "email": "fin@test.com", "deleted": False}
    assert body["status_reason"] == "audit" and body["status_changed_at"]
