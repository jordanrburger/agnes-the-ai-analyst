from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_wallet_reconcile_pg import (
    ADDR,
    USD,
    _rows,
    _run,
    _signed,
    _used_without_settlement,
    env,
)

__all__ = ["env"]


def _audit_rows(action):
    from src.repositories import audit_repo

    entries, _ = audit_repo().query(action_prefix=action, limit=100)
    return [r for r in entries if r["action"] == action]


def _all(env, kind):
    return _rows(env, "SELECT * FROM wallet_notices WHERE kind = :k ORDER BY created_at, id", k=kind)


def _unresolved(env, kind):
    return [n for n in _all(env, kind) if n["resolved_at"] is None]


def _enqueue(env, key, kind, payload):
    env["repo"].enqueue_notice(key, kind, {"grant": "wallet"}, payload)
    return _rows(env, "SELECT id FROM wallet_notices WHERE dedupe_key = :k", k=key)[0]["id"]



def _run_with_chain_at(env, now):
    chain = env["chain"]
    chain.add_block(chain.finalized + 1, timestamp=int(now.timestamp()))
    _run(env, now=now)

def test_purchase_notice_resolves_itself_when_the_purchase_leaves_signed(env):
    _run(env)
    purchase = _signed(env, valid_before=datetime.now(UTC) + timedelta(seconds=60))
    _used_without_settlement(env, purchase)
    _run_with_chain_at(env, datetime.now(UTC) + timedelta(minutes=16))
    assert len(_unresolved(env, "purchase.unresolved")) == 1
    assert env["repo"].mark_released(purchase["id"], "canceled")
    _run(env)
    notice = _all(env, "purchase.unresolved")[0]
    assert notice["resolved_at"] is not None and notice["resolved_by"] is None
    assert notice["resolution_note"].startswith("Resolved automatically: ")
    assert notice["dedupe_key"].endswith(f"#resolved:{notice['id']}")
    audits = _audit_rows("wallet.notice.auto_resolve")
    assert len(audits) == 1 and audits[0]["user_id"] == "system"
    assert audits[0]["resource"] == f"notice:{notice['id']}"
    _run(env)
    assert len(_audit_rows("wallet.notice.auto_resolve")) == 1


def test_sweep_clears_stale_notices_from_before_the_upgrade_and_is_idempotent(env):
    wid = env["wallet"]["id"]
    purchase = _signed(env)
    env["repo"].mark_released(purchase["id"], "canceled")
    stale_purchase = _enqueue(
        env, f"purchase.unresolved:{purchase['id']}", "purchase.unresolved", {"purchase_id": purchase["id"]}
    )
    stale_halt = _enqueue(env, f"wallet.scan_halted:{wid}:abc", "wallet.scan_halted", {"wallet_id": wid, "reason": "x"})
    still_signed = _signed(env)
    live_purchase = _enqueue(
        env, f"purchase.unresolved:{still_signed['id']}", "purchase.unresolved", {"purchase_id": still_signed["id"]}
    )
    unrecoverable = _enqueue(
        env, "access.delivery_unrecoverable:c1", "access.delivery_unrecoverable", {"credential_id": "c1"}
    )
    _enqueue(env, "access.delivery_recovered:c1", "access.delivery_recovered", {"credential_id": "c1"})
    other_credential = _enqueue(
        env, "access.delivery_unrecoverable:c2", "access.delivery_unrecoverable", {"credential_id": "c2"}
    )
    investigation = _enqueue(
        env, "wallet.outflow_unexplained:e1", "wallet.outflow_unexplained", {"wallet_id": wid, "amount_atomic": 1}
    )
    assert env["repo"].sweep_recovered_notices() == 3
    state = {r["id"]: r["resolved_at"] is not None for r in _rows(env, "SELECT id, resolved_at FROM wallet_notices")}
    assert state[stale_purchase] and state[stale_halt] and state[unrecoverable]
    assert not state[live_purchase] and not state[other_credential] and not state[investigation]
    assert env["repo"].sweep_recovered_notices() == 0


def test_halted_wallet_notice_is_not_swept_while_still_halted(env):
    wid = env["wallet"]["id"]
    _enqueue(env, f"wallet.scan_halted:{wid}:abc", "wallet.scan_halted", {"wallet_id": wid, "reason": "x"})
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'gap' WHERE id = :i"), {"i": wid})
    assert env["repo"].sweep_recovered_notices() == 0
    assert env["repo"].resume_scan(wid) is not None
    assert len(_unresolved(env, "wallet.scan_halted")) == 0


def test_low_balance_notice_of_a_retired_wallet_is_swept(env):
    wid = env["wallet"]["id"]
    _enqueue(env, f"wallet.low_balance:{wid}:2026-10-05", "wallet.low_balance", {"wallet_id": wid})
    assert env["repo"].sweep_recovered_notices() == 0
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET status = 'retired' WHERE id = :i"), {"i": wid})
    assert env["repo"].sweep_recovered_notices() == 1
    assert len(_unresolved(env, "wallet.low_balance")) == 0


def test_low_balance_recovers_and_recurs_on_the_same_day(env):
    chain = env["chain"]
    now = datetime.now(UTC)
    chain.balances[ADDR.lower()] = 2 * USD
    _run(env, now=now)
    assert len(_all(env, "wallet.low_balance")) == 1
    chain.unavailable = True
    _run(env, now=now)
    chain.unavailable = False
    assert len(_unresolved(env, "wallet.low_balance")) == 1
    chain.balances[ADDR.lower()] = 20 * USD
    _run(env, now=now)
    assert len(_unresolved(env, "wallet.low_balance")) == 0
    chain.balances[ADDR.lower()] = 2 * USD
    _run(env, now=now)
    assert len(_all(env, "wallet.low_balance")) == 2
    assert len(_unresolved(env, "wallet.low_balance")) == 1


def test_wrong_chain_notice_resolves_when_the_expected_chain_is_observed(env):
    chain = env["chain"]
    chain.chain_id_value = 1
    _run(env)
    assert len(_unresolved(env, "wallet.rpc_mismatch")) == 1
    chain.chain_id_value = 84532
    _run(env)
    assert len(_unresolved(env, "wallet.rpc_mismatch")) == 0
    chain.chain_id_value = 1
    _run(env)
    assert len(_all(env, "wallet.rpc_mismatch")) == 2


def test_resolution_is_scoped_to_its_own_entity(env):
    repo = env["repo"]
    a = _enqueue(env, "k1", "wallet.low_balance", {"wallet_id": "w-a"})
    b = _enqueue(env, "k2", "wallet.low_balance", {"wallet_id": "w-b"})
    c = _enqueue(env, "k3", "wallet.rpc_mismatch", {"network": "base", "chain_id": 1})
    d = _enqueue(env, "k4", "wallet.rpc_mismatch", {"network": "base-sepolia", "chain_id": 1})
    assert repo.resolve_notices_automatically("wallet.low_balance", {"wallet_id": "w-a"}, "ok") == 1
    assert repo.resolve_notices_automatically("wallet.rpc_mismatch", {"network": "base"}, "ok") == 1
    state = {r["id"]: r["resolved_at"] is not None for r in _rows(env, "SELECT id, resolved_at FROM wallet_notices")}
    assert state == {a: True, b: False, c: True, d: False}
    with pytest.raises(ValueError):
        repo.resolve_notices_automatically("wallet.low_balance", {"payload": "x"}, "ok")
    with pytest.raises(ValueError):
        repo.resolve_notices_automatically("wallet.low_balance", {}, "ok")


def test_a_human_resolution_is_never_overwritten(env):
    repo = env["repo"]
    nid = _enqueue(env, "k1", "wallet.low_balance", {"wallet_id": "w-a"})
    repo.resolve_notice(nid, "fin1", "handled")
    assert repo.resolve_notices_automatically("wallet.low_balance", {"wallet_id": "w-a"}, "ok") == 0
    row = repo.get_notice(nid)
    assert row["resolved_by"] == "fin1" and row["resolution_note"] == "handled"
    assert row["dedupe_key"] == "k1"
    assert _audit_rows("wallet.notice.auto_resolve") == []


def test_a_human_resolution_does_not_re_raise_the_same_day_but_an_automatic_one_does(env):
    repo = env["repo"]
    nid = _enqueue(env, "k1", "wallet.low_balance", {"wallet_id": "w-a"})
    repo.resolve_notice(nid, "fin1", "known, topping up tomorrow")
    assert repo.enqueue_notice("k1", "wallet.low_balance", {"grant": "wallet"}, {"wallet_id": "w-a"}) is False
    other = _enqueue(env, "k2", "wallet.low_balance", {"wallet_id": "w-b"})
    assert repo.resolve_notices_automatically("wallet.low_balance", {"wallet_id": "w-b"}, "ok") == 1
    assert repo.get_notice(other)["dedupe_key"] == f"k2#resolved:{other}"
    assert repo.enqueue_notice("k2", "wallet.low_balance", {"grant": "wallet"}, {"wallet_id": "w-b"}) is True


def test_audit_failure_rolls_the_automatic_resolution_back(env, monkeypatch):
    from src.wallet.control_audit import ControlAuditFailed

    nid = _enqueue(env, "k1", "wallet.low_balance", {"wallet_id": "w-a"})

    def broken(*_a, **_k):
        raise RuntimeError("audit down")

    monkeypatch.setattr("src.wallet.control_audit.insert_audit_row", broken)
    with pytest.raises(ControlAuditFailed):
        env["repo"].resolve_notices_automatically("wallet.low_balance", {"wallet_id": "w-a"}, "ok")
    row = env["repo"].get_notice(nid)
    assert row["resolved_at"] is None and row["dedupe_key"] == "k1"


def test_signed_alert_clock_starts_at_signing_not_reservation(env):
    _run(env)
    purchase = _signed(env, valid_before=datetime.now(UTC) + timedelta(seconds=30))
    old = datetime.now(UTC) - timedelta(hours=3)
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET reserved_at = :t WHERE id = :i"), {"t": old, "i": purchase["id"]}
        )
    _used_without_settlement(env, purchase)
    _run(env, now=datetime.now(UTC) + timedelta(minutes=1))
    assert _all(env, "purchase.unresolved") == []
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallet_purchases SET signed_at = NULL WHERE id = :i"), {"i": purchase["id"]})
    _run_with_chain_at(env, datetime.now(UTC) + timedelta(minutes=1))
    assert len(_all(env, "purchase.unresolved")) == 1


def test_alert_message_names_the_merchant_and_tolerates_old_payloads(env):
    from src.wallet.notices import render

    _run(env)
    purchase = _signed(env, valid_before=datetime.now(UTC) + timedelta(seconds=60))
    _used_without_settlement(env, purchase)
    _run_with_chain_at(env, datetime.now(UTC) + timedelta(minutes=16))
    payload = _all(env, "purchase.unresolved")[0]["payload"]
    assert payload["merchant_origin"] == "https://merchant.example.com"
    assert "https://merchant.example.com" in render("purchase.unresolved", payload)[1]
    historical = {"purchase_id": purchase["id"], "amount_atomic": USD}
    assert render("purchase.unresolved", historical)[1] == (
        "A signed Wallet Purchase of 1 USD has no Settlement on chain yet."
    )
    assert " to " not in render("purchase.canceled", historical)[1]


def test_resolved_notices_are_not_delivered_and_do_not_starve_the_batch(env, monkeypatch):
    from src.wallet import notices

    monkeypatch.setattr(notices, "DELIVERY_BATCH", 2)
    for index in range(4):
        nid = _enqueue(env, f"old{index}", "wallet.topup", {"amount_atomic": USD})
        env["repo"].resolve_notice(nid, "fin1", "done")
    pending = _enqueue(env, "fresh", "wallet.topup", {"amount_atomic": USD})
    delivered, failed = notices.deliver_pending(env["repo"])
    assert (delivered, failed) == (1, 0)
    assert env["repo"].get_notice(pending)["delivered_at"] is not None
    assert all(r["delivered_at"] is None for r in _all(env, "wallet.topup") if r["id"] != pending)


def test_notice_resolved_after_selection_is_not_sent(env):
    from src.wallet import notices

    nid = _enqueue(env, "k1", "wallet.low_balance", {"wallet_id": "w", "balance_atomic": 1, "threshold_atomic": 2})
    snapshot = env["repo"].get_notice(nid)
    env["repo"].resolve_notice(nid, "fin1", "done")
    holders = {"fin1": {"id": "fin1", "email": "fin@test.com"}}
    assert env["repo"].claim_notice(nid) is False
    assert notices._send(env["repo"], snapshot, holders) is True
    assert env["sent"] == [] and env["emails"] == []


def test_email_body_escapes_untrusted_text(env, monkeypatch):
    from src.wallet import notices

    bodies = []
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email",
        lambda user, subject, text, html_body: bodies.append(html_body) or True,
    )
    nid = _enqueue(
        env,
        "k1",
        "purchase.unresolved",
        {"purchase_id": "p", "amount_atomic": USD, "merchant_origin": "https://<script>alert(1)</script>"},
    )
    row = env["repo"].get_notice(nid)
    row["recipients"] = {"user_id": "u1"}
    assert notices._send(env["repo"], row, {}) is True
    assert bodies and "<script>" not in bodies[0] and "&lt;script&gt;" in bodies[0]


def test_urgent_mode_emails_every_urgent_kind_and_no_activity():
    from src.wallet.notices import email_allowed

    for kind in (
        "access.delivery_unrecoverable",
        "access.provisioning_failed",
        "wallet.outflow_unexplained",
        "purchase.unresolved",
    ):
        assert email_allowed("urgent", kind)
    for kind in ("merchant.new", "wallet.topup", "access.low_balance", "purchase.canceled"):
        assert not email_allowed("urgent", kind)
