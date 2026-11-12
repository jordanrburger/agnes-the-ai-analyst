from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from src.repositories.wallet_pg import JournalEntry
from src.wallet.chain import ChainUnavailable
from tests.db_pg.test_wallet_reconcile_pg import (
    ADDR,
    FUNDER,
    USD,
    USDC,
    _rows,
    _run,
    _signed,
    _tx,
    env,
)
from tests.wallet.fake_chain import FakeChain

__all__ = ["env"]

OTHER = "0x4444444444444444444444444444444444444444"
KIND = "wallet.balance_shortfall"


def _grant_holder(env):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="fin1", email="finance@test.com", name="Finance")
    group = user_groups_repo().create(name="Finance", description="finance", created_by="test")
    group_id = group["id"] if isinstance(group, dict) else group
    user_group_members_repo().add_member("fin1", group_id, source="admin")
    resource_grants_repo().create(group_id, "wallet", "default", assigned_by="test")


def _ledger(env, amount, wallet_id=None):
    account = f"wallet:{wallet_id or env['wallet']['id']}"
    env["repo"].append_journal([JournalEntry("funding", -amount, "topup"), JournalEntry(account, amount, "topup")])


def _chain_balance(env, amount, address=ADDR):
    env["chain"].balances[address.lower()] = amount


def _incidents(env):
    return _rows(env, "SELECT * FROM wallet_notices WHERE kind = :k ORDER BY created_at, id", k=KIND)


def _open(env):
    return [n for n in _incidents(env) if n["resolved_at"] is None]


def _started(env, ledger=100 * USD, balance=100 * USD):
    env["chain"].add_block(5)
    _run(env)
    _ledger(env, ledger)
    _chain_balance(env, balance)


def _reserve_only(env, amount):
    import secrets

    from src.wallet.limits import ReservationSettings

    now = datetime.now(UTC)
    purchase, _ = env["repo"].reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandate"]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id="u1",
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        fields={"method": "GET", "url": "https://merchant.example.com/d", "request_sha256": secrets.token_hex(8)},
        now=now,
        settings=ReservationSettings(duplicate_window_s=0, max_purchase_atomic=100 * USD, reserved_lease_s=3600),
        expected_mandate_revision=None,
    )
    return purchase


def test_no_incident_when_the_chain_holds_what_the_ledger_owes(env):
    _started(env)
    _run(env)
    assert _incidents(env) == []


def test_first_observation_opens_one_incident_and_delivers_it_once(env):
    _grant_holder(env)
    _started(env, balance=60 * USD)
    report = _run(env)
    incidents = _open(env)
    assert len(incidents) == 1
    notice = incidents[0]
    assert notice["dedupe_key"] == f"wallet.balance_shortfall:base-sepolia:{ADDR.lower()}"
    assert notice["payload"]["shortfall_atomic"] == 40 * USD
    assert notice["payload"]["ledger_atomic"] == 100 * USD
    assert notice["payload"]["signed_atomic"] == 0
    assert notice["payload"]["chain_balance_atomic"] == 60 * USD
    assert notice["delivered_at"] is not None
    assert report.notices_enqueued >= 1
    assert [p for u, p in env["sent"] if p["kind"] == KIND and u == "fin1"]


def test_later_observations_update_the_incident_without_delivering_again(env):
    _grant_holder(env)
    _started(env, balance=60 * USD)
    _run(env)
    first = _open(env)[0]
    delivered = len([1 for _, p in env["sent"] if p["kind"] == KIND])
    _chain_balance(env, 50 * USD)
    _run(env)
    incidents = _open(env)
    assert len(incidents) == 1
    updated = incidents[0]
    assert updated["id"] == first["id"]
    assert updated["payload"]["shortfall_atomic"] == 50 * USD
    assert updated["payload"]["chain_balance_atomic"] == 50 * USD
    assert updated["payload"]["first_observed_at"] == first["payload"]["first_observed_at"]
    assert updated["payload"]["last_observed_at"] >= first["payload"]["last_observed_at"]
    assert updated["created_at"] == first["created_at"]
    assert updated["delivered_at"] == first["delivered_at"]
    assert len([1 for _, p in env["sent"] if p["kind"] == KIND]) == delivered


def test_reserved_and_released_purchases_do_not_excuse_a_shortfall(env):
    _started(env, ledger=10 * USD, balance=5 * USD)
    signed = _signed(env, amount=USD)
    assert env["repo"].mark_released(signed["id"], "canceled")
    reserved = _reserve_only(env, 5 * USD)
    _run(env)
    assert _open(env)[0]["payload"]["shortfall_atomic"] == 5 * USD
    assert reserved["state"] == "reserved"


def test_signed_purchases_excuse_the_shortfall_up_to_their_amount_even_past_expiry(env):
    _started(env, ledger=10 * USD, balance=6 * USD)
    _signed(env, amount=4 * USD, valid_before=datetime.now(UTC) - timedelta(days=1))
    _run(env)
    assert _incidents(env) == []
    _chain_balance(env, 5 * USD)
    _run(env)
    assert _open(env)[0]["payload"]["shortfall_atomic"] == USD
    assert _open(env)[0]["payload"]["signed_atomic"] == 4 * USD


def test_unknown_ledger_never_raises_an_alarm(env):
    env["chain"].add_block(5)
    _chain_balance(env, 0)
    _run(env)
    assert _incidents(env) == []


def test_a_retired_sibling_generation_counts_toward_the_same_incident(env):
    _started(env, ledger=100 * USD, balance=60 * USD)
    old_id = env["wallet"]["id"]
    new = env["repo"].create_wallet(ADDR, "base-sepolia", USDC)
    assert new["id"] != old_id
    _run(env)
    incidents = _open(env)
    assert len(incidents) == 1
    assert incidents[0]["payload"]["shortfall_atomic"] == 40 * USD
    assert incidents[0]["payload"]["wallet_id"] == new["id"]
    _run(env)
    assert len(_incidents(env)) == 1


def test_another_address_never_offsets_the_deficit(env):
    _started(env, ledger=100 * USD, balance=60 * USD)
    other = env["repo"].create_wallet(OTHER, "base-sepolia", USDC)
    env["repo"].append_journal(
        [
            JournalEntry(f"wallet:{other['id']}", -50 * USD, "outflow_unexplained"),
            JournalEntry("unexplained", 50 * USD, "outflow_unexplained"),
        ]
    )
    env["repo"].create_wallet(ADDR, "base-sepolia", USDC)
    _run(env)
    assert _open(env)[0]["payload"]["shortfall_atomic"] == 40 * USD


def test_a_fully_retired_address_is_out_of_scope(env):
    _started(env, ledger=100 * USD, balance=0)
    env["repo"].retire_live_wallet()
    _run(env)
    assert _incidents(env) == []


def test_a_frozen_wallet_is_covered(env):
    _started(env, balance=60 * USD)
    env["repo"].set_wallet_status(env["wallet"]["id"], "frozen")
    _run(env)
    assert len(_open(env)) == 1


class _ScanFails(FakeChain):
    def events(self, *args, **kwargs):
        self._enter("events")
        raise ChainUnavailable("events: down")


def test_the_check_runs_when_the_scan_fails_and_before_any_scanning(env):
    env["chain"] = _ScanFails(balances=dict(env["chain"].balances))
    _started(env, balance=60 * USD)
    env["chain"].add_block(40)
    env["chain"].calls.clear()
    report = _run(env)
    assert report.failures
    assert len(_open(env)) == 1
    calls = env["chain"].calls
    assert calls.index("balance_at") < min(calls.index(c) for c in ("finalized_block", "events") if c in calls)


def test_the_check_runs_when_the_scan_is_halted(env):
    _started(env, balance=60 * USD)
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'halted for the test'"))
    report = _run(env)
    assert report.halted_wallets == 1
    assert len(_open(env)) == 1


def test_a_balance_rpc_failure_does_not_break_the_scan(env):
    chain = env["chain"]
    _run(env)
    chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=USD)
    report = _run(env)
    assert report.topups == 1
    assert _incidents(env) == []


def test_an_unavailable_finance_repository_does_not_break_the_scan(env, monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def unavailable():
        raise RequiresPostgresBackend("wallet_finance")

    monkeypatch.setattr("src.wallet.reconcile.wallet_finance_repo", unavailable)
    chain = env["chain"]
    _run(env)
    chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=USD)
    report = _run(env)
    assert report.topups == 1
    assert report.failures == []
    assert _incidents(env) == []


def test_a_failing_finance_repository_is_reported_and_the_scan_still_runs(env, monkeypatch):
    def broken():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr("src.wallet.reconcile.wallet_finance_repo", broken)
    chain = env["chain"]
    _run(env)
    chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=USD)
    report = _run(env)
    assert report.topups == 1
    assert {"wallet_id": "", "error": "balance_check_failed"} in report.failures


def test_a_block_behind_the_scan_cursor_neither_alarms_nor_clears(env):
    _started(env, balance=60 * USD)
    _run(env)
    assert len(_open(env)) == 1
    chain = env["chain"]
    chain.add_block(7)
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE wallets SET scan_cursor_block = 7, scan_cursor_hash = :h"), {"h": chain.blocks[7].hash}
        )
    chain.latest = 3
    chain.add_block(3)
    _chain_balance(env, 100 * USD)
    _run(env)
    assert len(_open(env)) == 1


def test_an_observation_older_than_the_incident_does_not_clear_it(env):
    _started(env, balance=60 * USD)
    chain = env["chain"]
    chain.add_block(20)
    chain.finalized = 5
    chain.latest = 20
    _run(env)
    assert _open(env)[0]["payload"]["block_number"] == 20
    chain.add_block(10)
    chain.finalized = 5
    chain.latest = 10
    _chain_balance(env, 100 * USD)
    _run(env)
    assert len(_open(env)) == 1
    chain.latest = 20
    _run(env)
    assert _open(env) == []


def test_an_older_shortfall_reading_never_rewinds_the_incident(env):
    _started(env, balance=60 * USD)
    chain = env["chain"]
    chain.add_block(20)
    chain.finalized = 5
    chain.latest = 20
    _run(env)
    chain.add_block(10)
    chain.finalized = 5
    chain.latest = 10
    _chain_balance(env, 50 * USD)
    _run(env)
    payload = _open(env)[0]["payload"]
    assert (payload["block_number"], payload["chain_balance_atomic"]) == (20, 60 * USD)
    chain.add_block(15)
    chain.finalized = 5
    chain.latest = 15
    _chain_balance(env, 100 * USD)
    _run(env)
    assert len(_open(env)) == 1


def test_an_unknown_observation_does_not_clear_an_incident(env):
    _started(env, balance=60 * USD)
    _run(env)
    env["chain"].unavailable = True
    _run(env)
    assert len(_open(env)) == 1


def test_the_incident_resolves_itself_when_the_deficit_is_accounted_for(env):
    _started(env, balance=60 * USD)
    _run(env)
    _chain_balance(env, 100 * USD)
    _run(env)
    notice = _incidents(env)[0]
    assert notice["resolved_at"] is not None and notice["resolved_by"] is None
    assert notice["resolution_note"] == (
        "Resolved automatically: The balance deficit is now accounted for in the ledger;"
        " review unexplained outflows if any."
    )
    assert _open(env) == []


def test_a_shortfall_that_returns_after_automatic_resolution_opens_a_new_incident(env):
    _grant_holder(env)
    _started(env, balance=60 * USD)
    _run(env)
    _chain_balance(env, 100 * USD)
    _run(env)
    _chain_balance(env, 30 * USD)
    _run(env)
    incidents = _incidents(env)
    assert len(incidents) == 2
    assert len(_open(env)) == 1
    assert _open(env)[0]["payload"]["shortfall_atomic"] == 70 * USD
    assert _open(env)[0]["delivered_at"] is not None


def test_a_shortfall_that_returns_after_manual_resolution_opens_a_new_incident(env):
    _started(env, balance=60 * USD)
    _run(env)
    first = _open(env)[0]
    assert env["repo"].resolve_notice(first["id"], "u1", "investigated")
    _run(env)
    incidents = _incidents(env)
    assert len(incidents) == 2
    resolved = next(n for n in incidents if n["id"] == first["id"])
    assert resolved["resolved_by"] == "u1" and resolved["resolution_note"] == "investigated"
    assert len(_open(env)) == 1 and _open(env)[0]["id"] != first["id"]
