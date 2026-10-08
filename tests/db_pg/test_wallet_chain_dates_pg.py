from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.wallet.fake_chain import FakeChain

USD = 1_000_000
ADDR = "0x1111111111111111111111111111111111111111"
PAY_TO = "0x2222222222222222222222222222222222222222"
FUNDER = "0x3333333333333333333333333333333333333333"
USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.repositories import users_repo, wallet_repo

    users_repo().create(id="u1", email="funder@test.com", name="Funder")
    repo = wallet_repo()
    wallet = repo.create_wallet(ADDR, "base-sepolia", USDC)
    repo.upsert_allowance("u1", 10 * USD, 100 * USD, False, "admin")
    mandate = repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id="s1",
        task="research the market",
        amount_atomic=50 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    merchant, _ = repo.upsert_merchant("https://merchant.example.com", PAY_TO, "base-sepolia", "a1")
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: None)
    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", lambda *a, **k: True)
    return {
        "repo": repo,
        "engine": pg_engine,
        "wallet": wallet,
        "mandate": mandate,
        "merchant": merchant,
        "chain": FakeChain(),
    }


def _reserve(env, at: datetime, amount=USD):
    from src.wallet.limits import ReservationSettings

    purchase, _ = env["repo"].reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandate"]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id="u1",
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        fields={"method": "GET", "url": "https://merchant.example.com/d", "request_sha256": uuid.uuid4().hex},
        now=at,
        settings=ReservationSettings(duplicate_window_s=0, max_purchase_atomic=100 * USD, reserved_lease_s=60),
        expected_mandate_revision=None,
    )
    return purchase


def _sign(env, purchase, at: datetime, amount=USD):
    nonce = "0x" + secrets.token_hex(32)
    authorization = {"from": ADDR, "to": PAY_TO, "value": str(amount), "nonce": nonce}
    assert env["repo"].mark_signed(purchase["id"], ADDR, authorization, nonce, at + timedelta(days=7), now=at)
    return env["repo"].get_purchase(purchase["id"])


def _run(env, now):
    from src.wallet.reconcile import reconcile_once

    return reconcile_once(now, lambda network: env["chain"])


def _rows(env, sql, **params):
    with env["engine"].connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text(sql), params).all()]


def _wallet(env):
    return _rows(env, "SELECT * FROM wallets WHERE id = :i", i=env["wallet"]["id"])[0]


def _tx() -> str:
    return "0x" + secrets.token_hex(32)


def _ts(at: datetime) -> int:
    return int(at.timestamp())


def test_three_dates_reservation_chain_ingestion(env):
    today = datetime.now(UTC).replace(microsecond=0)
    reserved_on = today - timedelta(days=3)
    settled_on = today - timedelta(days=2)
    _run(env, today - timedelta(days=4))
    purchase = _sign(env, _reserve(env, reserved_on, amount=2 * USD), reserved_on, amount=2 * USD)
    tx = _tx()
    env["chain"].add_block(5, timestamp=_ts(settled_on))
    env["chain"].emit("authorization_used", 5, tx, 0, nonce=purchase["nonce"])
    env["chain"].emit("transfer_out", 5, tx, 1, counterparty=PAY_TO, amount=2 * USD)

    report = _run(env, today)

    assert report.settled == 1
    settled = env["repo"].get_purchase(purchase["id"])
    assert settled["state"] == "settled"
    assert settled["reserved_at"] == reserved_on
    journal = _rows(env, "SELECT * FROM wallet_journal WHERE purchase_id = :p", p=purchase["id"])
    assert len(journal) == 2
    for entry in journal:
        assert entry["occurred_at"] == settled_on
        assert entry["recorded_at"] == today
        assert entry["time_basis"] == "chain"
    assert len({reserved_on.date(), settled_on.date(), today.date()}) == 3


def test_topup_and_unexplained_dated_by_block(env):
    now = datetime.now(UTC).replace(microsecond=0)
    funded_at = now - timedelta(days=5)
    drained_at = now - timedelta(days=1)
    _run(env, now)
    env["chain"].add_block(3, timestamp=_ts(funded_at))
    env["chain"].emit("transfer_in", 3, _tx(), 0, counterparty=FUNDER, amount=7 * USD)
    env["chain"].add_block(4, timestamp=_ts(drained_at))
    env["chain"].emit("transfer_out", 4, _tx(), 0, counterparty=FUNDER, amount=USD)

    report = _run(env, now)

    assert report.topups == 1 and report.unexplained == 1
    topup = _rows(env, "SELECT * FROM wallet_journal WHERE kind = 'topup'")
    unexplained = _rows(env, "SELECT * FROM wallet_journal WHERE kind = 'outflow_unexplained'")
    assert {r["occurred_at"] for r in topup} == {funded_at}
    assert {r["occurred_at"] for r in unexplained} == {drained_at}
    assert {r["time_basis"] for r in topup + unexplained} == {"chain"}
    assert {r["recorded_at"] for r in topup + unexplained} == {now}
    events = _rows(env, "SELECT block_number, block_time FROM wallet_chain_events ORDER BY block_number")
    assert [(e["block_number"], e["block_time"]) for e in events] == [(3, funded_at), (4, drained_at)]


def test_manual_journal_stays_recorded_basis(env):
    from src.repositories.wallet_pg import JournalEntry

    env["repo"].append_journal([JournalEntry("funding", -1, "topup"), JournalEntry("wallet:x", 1, "topup")])

    assert {r["time_basis"] for r in _rows(env, "SELECT * FROM wallet_journal")} == {"recorded"}


def test_signed_and_send_timestamps(env):
    repo = env["repo"]
    reserved = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    purchase = _reserve(env, reserved)
    assert repo.get_purchase(purchase["id"])["signed_at"] is None
    signed = _sign(env, purchase, reserved + timedelta(seconds=1))
    assert signed["signed_at"] == reserved + timedelta(seconds=1)
    assert signed["first_sent_at"] is None and signed["last_sent_at"] is None

    first = reserved + timedelta(seconds=2)
    second = reserved + timedelta(seconds=9)
    repo.record_send(purchase["id"], 502, {}, b"", None, False, None, now=first)
    sent = repo.get_purchase(purchase["id"])
    assert (sent["first_sent_at"], sent["last_sent_at"]) == (first, first)
    repo.record_send(purchase["id"], 200, {}, b"{}", None, False, None, now=second)
    sent = repo.get_purchase(purchase["id"])
    assert (sent["first_sent_at"], sent["last_sent_at"]) == (first, second)
    assert sent["send_attempts"] == 2


def test_scan_checked_at_on_success_and_no_new_block_only(env):
    first = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    _run(env, first)
    assert _wallet(env)["scan_checked_at"] is None

    scanned = first + timedelta(minutes=1)
    env["chain"].add_block(3)
    _run(env, scanned)
    assert _wallet(env)["scan_checked_at"] == scanned

    idle = first + timedelta(minutes=2)
    _run(env, idle)
    assert _wallet(env)["scan_checked_at"] == idle


def test_scan_checked_at_unchanged_on_failure_and_init(env):
    first = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    _run(env, first)
    assert _wallet(env)["scan_checked_at"] is None
    env["chain"].add_block(3)
    checked = first + timedelta(minutes=1)
    _run(env, checked)

    env["chain"].unavailable = True
    env["chain"].add_block(4)
    report = _run(env, first + timedelta(minutes=2))
    assert report.failures
    assert _wallet(env)["scan_checked_at"] == checked

    env["chain"].unavailable = False
    env["chain"].blocks[3] = (
        env["chain"]
        .blocks[3]
        .__class__(number=3, hash="0x" + "ef" * 32, parent_hash=env["chain"].blocks[3].parent_hash, timestamp=0)
    )
    report = _run(env, first + timedelta(minutes=3))
    assert report.halted_wallets == 1
    assert _wallet(env)["scan_halted_reason"]
    assert _wallet(env)["scan_checked_at"] == checked


def test_settlement_of_undated_event_is_recorded_basis(env):
    reserved = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
    purchase = _sign(env, _reserve(env, reserved), reserved)
    recorded = reserved + timedelta(days=1)

    assert env["repo"].mark_settled(purchase["id"], "undated-event", _tx(), 9, now=recorded)

    journal = _rows(env, "SELECT * FROM wallet_journal WHERE purchase_id = :p", p=purchase["id"])
    assert len(journal) == 2
    for entry in journal:
        assert entry["time_basis"] == "recorded"
        assert entry["occurred_at"] == recorded == entry["recorded_at"]


def test_catch_up_dates_a_bounded_number_of_blocks_per_round(env, monkeypatch):
    from src.wallet import reconcile

    monkeypatch.setattr(reconcile, "MAX_SCAN_ROUNDS", 1)
    monkeypatch.setattr(reconcile, "MAX_DATED_BLOCKS", 2)
    now = datetime.now(UTC).replace(microsecond=0)
    _run(env, now)
    for number in (3, 4, 5, 6):
        env["chain"].add_block(number, timestamp=_ts(now - timedelta(hours=number)))
        env["chain"].emit("transfer_in", number, _tx(), 0, counterparty=FUNDER, amount=USD)

    assert _run(env, now).topups == 2
    assert _wallet(env)["scan_cursor_block"] == 4
    assert _run(env, now).topups == 2
    assert _wallet(env)["scan_cursor_block"] == 6
    times = {r["occurred_at"] for r in _rows(env, "SELECT occurred_at FROM wallet_journal WHERE kind = 'topup'")}
    assert times == {now - timedelta(hours=n) for n in (3, 4, 5, 6)}
