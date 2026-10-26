# ruff: noqa: F811
from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from tests._wait import wait_until
from tests.db_pg.test_wallet_finance import API, USD, _halt, _sign, chain, env  # noqa: F401
from tests.db_pg.test_wallet_finance import _reserve as _reserve_one


def _reserve(env, amount=USD):
    purchase = _reserve_one(env, amount=amount, url=f"https://m.example/{uuid.uuid4().hex}")
    _sign(env, purchase)
    return purchase


def _settings(monkeypatch, **values):
    from app.api import wallet_export
    from app.instance_config import get_value as real

    def fake(section, key, default=None):
        if section == "wallet" and key in values:
            return values[key]
        return real(section, key, default=default)

    monkeypatch.setattr(wallet_export, "get_value", fake)


def _purchases_export(order="desc"):
    from app.api.wallet_finance import _open_purchases_export
    from src.repositories.wallet_finance_pg import PurchaseFilter

    return _open_purchases_export(PurchaseFilter(), "reserved_at", order, {})


def _idle_in_transaction() -> int:
    from src.repositories import wallet_finance_repo

    with wallet_finance_repo()._engine.connect() as conn:
        return conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                " AND state = 'idle in transaction' AND pid <> pg_backend_pid()"
            )
        ).scalar_one()


def _checked_out():
    from src.repositories import wallet_finance_repo

    return wallet_finance_repo()._engine.pool.checkedout()


def test_closing_a_started_export_releases_its_connection_and_slot(env):
    from app.api import wallet_export

    _reserve(env)
    _reserve(env)
    baseline = _checked_out()
    _, stream = _purchases_export()
    assert _checked_out() == baseline + 1
    assert wallet_export.running_exports() == 1
    next(stream)
    stream.close()
    assert _checked_out() == baseline
    assert wallet_export.running_exports() == 0
    stream.close()
    with pytest.raises(StopIteration):
        next(stream)


def test_closing_an_unstarted_export_releases_its_connection_and_slot(env):
    from app.api import wallet_export

    baseline = _checked_out()
    _, stream = _purchases_export()
    stream.close()
    assert _checked_out() == baseline
    assert wallet_export.running_exports() == 0


def test_a_finished_export_releases_its_connection_and_slot(env):
    from app.api import wallet_export

    _reserve(env)
    baseline = _checked_out()
    _, stream = _purchases_export()
    lines = list(stream)
    assert len(lines) == 2
    assert _checked_out() == baseline
    assert wallet_export.running_exports() == 0


def test_exports_over_the_cap_are_refused(env, monkeypatch):
    _settings(monkeypatch, export_max_concurrent=1)
    _, held = _purchases_export()
    try:
        with pytest.raises(HTTPException) as refused:
            _purchases_export()
        assert refused.value.status_code == 429
        assert refused.value.detail["code"] == "export_busy"
        r = env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params={"format": "csv"})
        assert r.status_code == 429 and r.json()["detail"]["code"] == "export_busy"
        r = env["client"].get(f"{API}/finance/ledger", headers=env["fin"], params={"format": "csv"})
        assert r.status_code == 429 and r.json()["detail"]["code"] == "export_busy"
    finally:
        held.close()
    r = env["client"].get(f"{API}/finance/purchases", headers=env["fin"], params={"format": "csv"})
    assert r.status_code == 200


def test_export_transaction_carries_the_configured_timeouts(env, monkeypatch):
    from src.repositories import wallet_finance_pg, wallet_finance_repo

    seen = {}
    real = wallet_finance_pg._as_of

    def spy(conn):
        seen["statement"] = conn.execute(sa.text("SHOW statement_timeout")).scalar_one()
        seen["idle"] = conn.execute(sa.text("SHOW idle_in_transaction_session_timeout")).scalar_one()
        return real(conn)

    monkeypatch.setattr(wallet_finance_pg, "_as_of", spy)
    _settings(monkeypatch, export_timeout_seconds=7)
    _, stream = _purchases_export()
    stream.close()
    assert seen == {"statement": "7s", "idle": "7s"}
    seen.clear()
    with wallet_finance_repo().export_ledger(env["wallet"]["id"], since=None, until=None, kind=None, timeout_ms=3000):
        pass
    assert seen == {"statement": "3s", "idle": "3s"}


def test_a_stalled_export_is_cut_off_by_the_idle_timeout(env):
    from src.repositories import wallet_finance_repo
    from src.repositories.wallet_finance_pg import PurchaseFilter

    for _ in range(3):
        _reserve(env)
    baseline = _checked_out()
    with (
        pytest.raises(sa.exc.DBAPIError),
        wallet_finance_repo().export_purchases(PurchaseFilter(), sort="reserved_at", order="desc", timeout_ms=200) as (
            _,
            rows,
        ),
    ):
        wait_until(lambda: _idle_in_transaction() >= 1, timeout=10)
        wait_until(lambda: _idle_in_transaction() == 0, timeout=10)
        list(rows)
    assert _checked_out() == baseline


def test_transition_without_live_wallet_does_not_touch_the_wallet(env, monkeypatch):
    from src.repositories.wallet_pg import WalletPgRepository

    env["repo"].retire_live_wallet()

    def forbidden(*_a, **_k):
        raise AssertionError("transition attempted without a live wallet")

    monkeypatch.setattr(WalletPgRepository, "transition_live_wallet", forbidden)
    r = env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "x"})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "wallet_not_provisioned"


def _audit_down(monkeypatch):
    from src.wallet import control_audit

    def broken(*_a, **_k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(control_audit, "insert_audit_row", broken)


def test_freeze_is_rolled_back_when_its_audit_record_fails(env, monkeypatch):
    _audit_down(monkeypatch)
    r = env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "incident"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "control_audit_failed"
    assert env["repo"].get_active_wallet()["status"] == "active"


def test_merchant_block_is_rolled_back_when_its_audit_record_fails(env, monkeypatch):
    merchant = env["merchant"]
    _audit_down(monkeypatch)
    r = env["client"].patch(
        f"{API}/merchants/{merchant['id']}", headers=env["fin"], json={"status": "blocked", "reason": "fraud"}
    )
    assert r.status_code == 503 and r.json()["detail"]["code"] == "control_audit_failed"
    current = next(m for m in env["repo"].list_merchants() if m["id"] == merchant["id"])
    assert current["status"] == merchant["status"]


def test_resume_scan_is_rolled_back_when_its_audit_record_fails(env, monkeypatch):
    _halt(env)
    _audit_down(monkeypatch)
    r = env["client"].post(f"{API}/resume-scan", headers=env["fin"], json={"reason": "checked"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "control_audit_failed"
    assert env["repo"].get_wallet(env["wallet"]["id"])["scan_halted_reason"]


def test_successful_control_writes_one_audit_record(env):
    from src.repositories import audit_repo

    r = env["client"].post(f"{API}/freeze", headers=env["fin"], json={"reason": "incident"})
    assert r.status_code == 200, r.text
    entries, _ = audit_repo().query(action_prefix="wallet.freeze", limit=10)
    rows = [e for e in entries if e["action"] == "wallet.freeze" and e["resource"] == f"wallet:{env['wallet']['id']}"]
    assert len(rows) == 1
    params = rows[0]["params"]
    assert params["before"]["status"] == "active" and params["after"]["status"] == "frozen"
    assert params["reason"] == "incident"
