from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.wallet.chain import Block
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
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: True)
    sent: list[tuple[str, dict]] = []
    emails: list[tuple[str, str]] = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: sent.append((user, payload)))
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email",
        lambda user, subject, text, html_body: emails.append((user["id"], subject)) or True,
    )
    return {
        "repo": repo,
        "engine": pg_engine,
        "wallet": wallet,
        "mandate": mandate,
        "merchant": merchant,
        "chain": FakeChain(),
        "sent": sent,
        "emails": emails,
    }


def _signed(env, amount=USD, valid_before=None):
    from src.wallet.limits import ReservationSettings

    repo = env["repo"]
    now = datetime.now(UTC)
    purchase, _ = repo.reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandate"]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id="u1",
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        fields={"method": "GET", "url": "https://merchant.example.com/d", "request_sha256": uuid.uuid4().hex},
        now=now,
        settings=ReservationSettings(duplicate_window_s=0, max_purchase_atomic=100 * USD, reserved_lease_s=60),
        expected_mandate_revision=None,
    )
    nonce = "0x" + secrets.token_hex(32)
    valid_before = valid_before or now + timedelta(days=1)
    authorization = {"from": ADDR, "to": PAY_TO, "value": str(amount), "nonce": nonce}
    assert repo.mark_signed(purchase["id"], ADDR, authorization, nonce, valid_before, now=now)
    return repo.get_purchase(purchase["id"])


def _run(env, now=None, clock=None):
    from src.wallet.reconcile import reconcile_once

    extra = {} if clock is None else {"clock": clock}
    return reconcile_once(now or datetime.now(UTC), lambda network: env["chain"], **extra)


def _rows(env, sql, **params):
    with env["engine"].connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text(sql), params).all()]


def _wallet(env):
    return _rows(env, "SELECT * FROM wallets WHERE id = :i", i=env["wallet"]["id"])[0]


def _notices(env, prefix):
    return _rows(env, "SELECT * FROM wallet_notices WHERE dedupe_key LIKE :p", p=prefix + "%")


def _tx() -> str:
    return "0x" + secrets.token_hex(32)


def test_reconciler_settles_only_on_chain_evidence(env):
    chain = env["chain"]
    _run(env)
    purchase = _signed(env, amount=2 * USD)
    env["repo"].record_send(purchase["id"], 200, {}, b"{}", None, False, {"success": True, "transaction": _tx()})
    chain.add_block(3)
    _run(env)
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"

    tx = _tx()
    chain.emit("authorization_used", 5, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", 5, tx, 1, counterparty=PAY_TO, amount=2 * USD)
    report = _run(env)

    settled = env["repo"].get_purchase(purchase["id"])
    assert settled["state"] == "settled"
    assert settled["tx_hash"] == tx
    assert settled["block_number"] == 5
    assert report.settled == 1
    journal = _rows(env, "SELECT * FROM wallet_journal WHERE purchase_id = :p", p=purchase["id"])
    assert sorted(j["amount_atomic"] for j in journal) == [-2 * USD, 2 * USD]
    assert not _rows(env, "SELECT * FROM wallet_journal WHERE kind = 'outflow_unexplained'")


def test_failed_receipt_or_wrong_payee_does_not_settle(env):
    chain = env["chain"]
    _run(env)
    purchase = _signed(env, amount=USD)
    tx = _tx()
    chain.emit("authorization_used", 2, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", 2, tx, 1, counterparty=FUNDER, amount=USD)
    _run(env)
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"

    other = _signed(env, amount=USD)
    tx2 = _tx()
    chain.emit("authorization_used", 3, tx2, 0, nonce=other["nonce"])
    chain.emit("transfer_out", 3, tx2, 1, counterparty=PAY_TO, amount=USD)
    chain.failed_receipts.add(tx2)
    _run(env)
    assert env["repo"].get_purchase(other["id"])["state"] == "signed"


def test_cancellation_releases_and_alerts(env):
    chain = env["chain"]
    _run(env)
    purchase = _signed(env)
    chain.emit("authorization_canceled", 4, _tx(), 0, nonce=purchase["nonce"])
    report = _run(env)

    row = env["repo"].get_purchase(purchase["id"])
    assert row["state"] == "released"
    assert row["refusal"] == "canceled"
    assert report.released == 1
    notices = _notices(env, f"purchase.canceled:{purchase['id']}")
    assert len(notices) == 1
    assert notices[0]["recipients"] == {"grant": "wallet"}


def test_release_uses_chain_time_not_wall_clock(env):
    chain = env["chain"]
    _run(env)
    valid_before = datetime.now(UTC) - timedelta(hours=1)
    purchase = _signed(env, valid_before=valid_before)
    chain.add_block(10, timestamp=int(valid_before.timestamp()) - 5)
    _run(env)
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"

    chain.add_block(11, timestamp=int(valid_before.timestamp()) + 1)
    _run(env)
    row = env["repo"].get_purchase(purchase["id"])
    assert row["state"] == "released"
    assert row["refusal"] == "expired_unused"


def test_unresolved_purchase_alerts_after_threshold(env):
    _run(env)
    purchase = _signed(env, valid_before=datetime.now(UTC) + timedelta(seconds=60))
    _run(env)
    assert not _notices(env, "purchase.unresolved:")
    _used_without_settlement(env, purchase)
    _advance(env, datetime.now(UTC) + timedelta(minutes=16))
    notices = _notices(env, f"purchase.unresolved:{purchase['id']}")
    assert len(notices) == 1


def _advance(env, at):
    chain = env["chain"]
    chain.add_block(chain.finalized + 1, timestamp=int(at.timestamp()))
    _run(env, now=at)


def _used_without_settlement(env, purchase):
    chain = env["chain"]
    tx = _tx()
    block = chain.finalized + 1
    chain.emit("authorization_used", block, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", block, tx, 1, counterparty=FUNDER, amount=purchase["amount_atomic"])


def test_no_unresolved_alert_inside_the_purchases_own_window(env):
    _run(env)
    purchase = _signed(env, valid_before=datetime.now(UTC) + timedelta(minutes=30))
    _advance(env, datetime.now(UTC) + timedelta(minutes=20))
    assert not _notices(env, "purchase.unresolved:")
    row = env["repo"].get_purchase(purchase["id"])
    assert row["state"] == "signed"
    assert env["repo"].usage_for(mandate_id=env["mandate"]["id"]).outstanding == purchase["amount_atomic"]


def test_unresolved_alert_waits_for_the_later_of_threshold_and_window(env):
    _run(env)
    valid_before = datetime.now(UTC) + timedelta(minutes=30)
    purchase = _signed(env, valid_before=valid_before)
    _used_without_settlement(env, purchase)
    _advance(env, datetime.now(UTC) + timedelta(minutes=20))
    assert not _notices(env, "purchase.unresolved:")
    _advance(env, valid_before + timedelta(minutes=1))
    assert len(_notices(env, f"purchase.unresolved:{purchase['id']}")) == 1
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"


def test_a_changed_ceiling_does_not_move_an_existing_purchases_alert(env, monkeypatch):
    from src.wallet import settings as wallet_settings

    _run(env)
    valid_before = datetime.now(UTC) + timedelta(minutes=30)
    purchase = _signed(env, valid_before=valid_before)
    monkeypatch.setattr(wallet_settings, "get_value", lambda *keys, default=None: 60)
    _advance(env, datetime.now(UTC) + timedelta(minutes=20))
    assert not _notices(env, "purchase.unresolved:")
    assert env["repo"].get_purchase(purchase["id"])["valid_before"] == valid_before


def test_a_signed_purchase_stays_outstanding_until_expired_unused(env):
    _run(env)
    valid_before = datetime.now(UTC) + timedelta(minutes=30)
    purchase = _signed(env, valid_before=valid_before)
    usage = env["repo"].usage_for(mandate_id=env["mandate"]["id"])
    assert usage.outstanding == purchase["amount_atomic"]
    _advance(env, valid_before + timedelta(seconds=1))
    assert env["repo"].get_purchase(purchase["id"])["refusal"] == "expired_unused"
    assert env["repo"].usage_for(mandate_id=env["mandate"]["id"]).outstanding == 0


def test_no_unresolved_alert_while_the_scan_has_not_covered_the_alert_window(env):
    _run(env)
    _signed(env)
    _run(env, now=datetime.now(UTC) + timedelta(minutes=16))
    assert not _notices(env, "purchase.unresolved:")


def test_cursor_hash_mismatch_halts_scan_until_resumed(env):
    chain = env["chain"]
    _run(env)
    cursor = _wallet(env)["scan_cursor_block"]
    valid_before = datetime.now(UTC) - timedelta(hours=1)
    purchase = _signed(env, valid_before=valid_before)
    chain.blocks[cursor] = Block(cursor, "0x" + "ab" * 32, "0x" + "00" * 32, 0)
    chain.add_block(20, timestamp=int(valid_before.timestamp()) + 100)
    report = _run(env)

    assert report.halted_wallets == 1
    assert _wallet(env)["scan_halted_reason"]
    assert _wallet(env)["scan_cursor_block"] == cursor
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"
    assert len(_notices(env, f"wallet.scan_halted:{env['wallet']['id']}:")) == 1

    _run(env)
    assert len(_notices(env, f"wallet.scan_halted:{env['wallet']['id']}:")) == 1
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"

    resumed = env["repo"].resume_scan(env["wallet"]["id"])
    assert resumed is not None and resumed[1]["scan_halted_reason"] is None
    assert env["repo"].resume_scan(env["wallet"]["id"]) is None
    _run(env)
    assert "recorded hash" in _wallet(env)["scan_halted_reason"]
    halts = _notices(env, f"wallet.scan_halted:{env['wallet']['id']}:")
    assert len(halts) == 2
    assert sorted(h["resolved_at"] is None for h in halts) == [False, True]

    env["repo"].resume_scan(env["wallet"]["id"])
    chain.blocks[cursor] = Block(cursor, "0x" + f"{cursor:064x}", "0x" + "00" * 32, 0)
    _run(env)
    assert _wallet(env)["scan_halted_reason"] is None
    assert env["repo"].get_purchase(purchase["id"])["state"] == "released"


def test_rpc_on_the_wrong_chain_is_a_transient_failure_not_a_halt(env):
    chain = env["chain"]
    chain.chain_id_value = 1
    report = _run(env)
    assert report.halted_wallets == 0
    assert _wallet(env)["scan_halted_reason"] is None
    assert report.failures == [{"wallet_id": env["wallet"]["id"], "error": "RPC for base-sepolia points at chain 1"}]
    _run(env)
    assert len(_notices(env, "wallet.rpc_mismatch:base-sepolia:1:")) == 1
    assert not _notices(env, "wallet.scan_halted:")

    chain.chain_id_value = 84532
    report = _run(env)
    assert report.failures == []
    assert _wallet(env)["scan_cursor_hash"] is not None


def _retired_with_signed_purchase(env):
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state, nonce, valid_before)"
                " VALUES (:id, :w, :m, 'u1', 'u1', 'a1', :id, 'GET', 'https://merchant.example.com/d', 'x', 1,"
                " 'signed', :nonce, :vb)"
            ),
            {
                "id": uuid.uuid4().hex,
                "w": env["wallet"]["id"],
                "m": env["mandate"]["id"],
                "nonce": "0x" + secrets.token_hex(32),
                "vb": datetime.now(UTC) + timedelta(days=1),
            },
        )
        return conn.execute(sa.text("SELECT id FROM wallet_purchases WHERE state = 'signed'")).scalar_one()


def test_each_wallet_is_reconciled_on_its_own_networks_rpc(env):
    from src.wallet.networks import network_for
    from src.wallet.reconcile import reconcile_once

    base = network_for("base")
    env["repo"].create_wallet("0x4444444444444444444444444444444444444444", base.key, base.usdc)
    sepolia_signed = _retired_with_signed_purchase(env)
    chains = {"base-sepolia": env["chain"], "base": FakeChain(chain_id_value=base.chain_id)}
    asked: list[str] = []

    def chain_for(network):
        asked.append(network)
        return chains[network]

    report = reconcile_once(datetime.now(UTC), chain_for)
    assert report.failures == []
    assert sorted(set(asked)) == ["base", "base-sepolia"]
    assert all(w["scan_halted_reason"] is None for w in _rows(env, "SELECT * FROM wallets"))
    assert env["repo"].get_purchase(sepolia_signed)["state"] == "signed"


def test_a_network_without_rpc_fails_only_its_wallets(env):
    from src.wallet.networks import network_for
    from src.wallet.reconcile import reconcile_once
    from src.wallet.refusals import Refusal, WalletRefused

    base = network_for("base")
    base_wallet = env["repo"].create_wallet("0x4444444444444444444444444444444444444444", base.key, base.usdc)
    _retired_with_signed_purchase(env)

    def chain_for(network):
        if network == "base":
            raise WalletRefused(Refusal.wallet_not_configured, "rpc url for base is not set")
        return env["chain"]

    report = reconcile_once(datetime.now(UTC), chain_for)
    assert [f["wallet_id"] for f in report.failures] == [base_wallet["id"]]
    assert _wallet(env)["scan_cursor_hash"] is not None


def test_halted_wallet_refuses_new_reservations_and_signing(env):
    from src.wallet.limits import ReservationSettings
    from src.wallet.refusals import Refusal, WalletRefused

    repo = env["repo"]
    now = datetime.now(UTC)
    settings = ReservationSettings(duplicate_window_s=0, max_purchase_atomic=100 * USD, reserved_lease_s=60)

    def reserve():
        return repo.reserve_purchase(
            wallet_id=env["wallet"]["id"],
            mandate_id=env["mandate"]["id"],
            merchant_id=env["merchant"]["id"],
            funding_user_id="u1",
            idempotency_key=uuid.uuid4().hex,
            amount=USD,
            fields={"method": "GET", "url": "https://merchant.example.com/d", "request_sha256": uuid.uuid4().hex},
            now=now,
            settings=settings,
            expected_mandate_revision=None,
        )[0]

    pending = reserve()
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_halted_reason = 'checked by hand'"))
    with pytest.raises(WalletRefused) as exc:
        reserve()
    assert exc.value.code is Refusal.wallet_halted
    nonce = "0x" + secrets.token_hex(32)
    assert not repo.mark_signed(pending["id"], ADDR, {"nonce": nonce}, nonce, now + timedelta(days=1), now=now)
    released = repo.get_purchase(pending["id"])
    assert released["state"] == "released"
    assert released["refusal"] == "wallet_halted"


def test_crash_after_ingest_cannot_skip_journal(env, monkeypatch):
    from src.repositories import wallet_pg

    chain = env["chain"]
    _run(env)
    start = _wallet(env)["scan_cursor_block"]
    chain.emit("transfer_in", 3, _tx(), 0, counterparty=FUNDER, amount=5 * USD)
    real = wallet_pg._insert_journal

    def boom(conn, entries):
        raise RuntimeError("crash after ingest")

    monkeypatch.setattr(wallet_pg, "_insert_journal", boom)
    report = _run(env)
    assert report.failures
    assert not _rows(env, "SELECT * FROM wallet_chain_events")
    assert _wallet(env)["scan_cursor_block"] == start

    monkeypatch.setattr(wallet_pg, "_insert_journal", real)
    _run(env)
    assert len(_rows(env, "SELECT * FROM wallet_chain_events")) == 1
    assert len(_rows(env, "SELECT * FROM wallet_journal WHERE kind = 'topup'")) == 2
    assert _wallet(env)["scan_cursor_block"] == 3


def test_rescan_is_idempotent(env):
    chain = env["chain"]
    _run(env)
    start = _wallet(env)
    chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=USD)
    chain.emit("transfer_out", 3, _tx(), 0, counterparty=PAY_TO, amount=USD)
    _run(env)
    events = _rows(env, "SELECT id FROM wallet_chain_events ORDER BY id")
    journal = _rows(env, "SELECT id FROM wallet_journal ORDER BY id")
    notices = _rows(env, "SELECT id FROM wallet_notices ORDER BY id")

    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE wallets SET scan_cursor_block = :b, scan_cursor_hash = :h"),
            {"b": start["scan_cursor_block"], "h": start["scan_cursor_hash"]},
        )
    _run(env)
    assert _rows(env, "SELECT id FROM wallet_chain_events ORDER BY id") == events
    assert _rows(env, "SELECT id FROM wallet_journal ORDER BY id") == journal
    assert _rows(env, "SELECT id FROM wallet_notices ORDER BY id") == notices
    assert _wallet(env)["scan_cursor_block"] == 3


def test_scan_is_bounded_per_window(env, monkeypatch):
    from src.wallet import reconcile

    monkeypatch.setattr(reconcile, "MAX_SCAN_BLOCKS", 5)
    monkeypatch.setattr(reconcile, "MAX_SCAN_ROUNDS", 2)
    chain = env["chain"]
    _run(env)
    for number in range(1, 21):
        chain.add_block(number)
    _run(env)
    assert _wallet(env)["scan_cursor_block"] == 10
    _run(env)
    assert _wallet(env)["scan_cursor_block"] == 20


def test_scan_records_the_time_of_the_block_it_read_through(env):
    chain = env["chain"]
    _run(env)
    started = _wallet(env)
    assert started["scan_cursor_time"] == datetime.fromtimestamp(
        chain.blocks[started["scan_cursor_block"]].timestamp, UTC
    )
    stamp = int(datetime(2026, 3, 1, tzinfo=UTC).timestamp())
    for number in range(started["scan_cursor_block"] + 1, started["scan_cursor_block"] + 4):
        chain.add_block(number, timestamp=stamp + number)
    _run(env)
    moved = _wallet(env)
    assert moved["scan_cursor_time"] == datetime.fromtimestamp(stamp + moved["scan_cursor_block"], UTC)


def test_incoming_transfer_records_topup_once(env):
    chain = env["chain"]
    _run(env)
    event = chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=7 * USD)
    report = _run(env)
    _run(env)
    assert report.topups == 1
    journal = _rows(env, "SELECT account, amount_atomic FROM wallet_journal WHERE kind = 'topup'")
    assert sorted((j["account"], j["amount_atomic"]) for j in journal) == [
        ("funding", -7 * USD),
        (f"wallet:{env['wallet']['id']}", 7 * USD),
    ]
    row = _rows(env, "SELECT id FROM wallet_chain_events WHERE tx_hash = :t", t=event.tx_hash)[0]
    assert len(_notices(env, f"wallet.topup:{row['id']}")) == 1


def test_unexplained_outflow_alerts(env):
    chain = env["chain"]
    _run(env)
    event = chain.emit("transfer_out", 2, _tx(), 0, counterparty=FUNDER, amount=3 * USD)
    report = _run(env)
    assert report.unexplained == 1
    journal = _rows(env, "SELECT account, amount_atomic FROM wallet_journal WHERE kind = 'outflow_unexplained'")
    assert sorted((j["account"], j["amount_atomic"]) for j in journal) == [
        ("unexplained", 3 * USD),
        (f"wallet:{env['wallet']['id']}", -3 * USD),
    ]
    row = _rows(env, "SELECT id FROM wallet_chain_events WHERE tx_hash = :t", t=event.tx_hash)[0]
    assert len(_notices(env, f"wallet.outflow_unexplained:{row['id']}")) == 1


def test_low_balance_and_allowance_notices(env):
    env["chain"].balances[ADDR.lower()] = 2 * USD
    _signed(env, amount=8 * USD)
    now = datetime.now(UTC)
    _run(env, now=now)
    _run(env, now=now)
    assert len(_notices(env, f"wallet.low_balance:{env['wallet']['id']}:{now:%Y-%m-%d}")) == 1
    daily = _notices(env, f"allowance.80:u1:{now:%Y-%m-%d}")
    assert len(daily) == 1
    assert daily[0]["recipients"] == {"grant": "wallet", "user_id": "u1"}
    assert not _notices(env, "allowance.100:")
    assert not _rows(env, "SELECT id FROM wallet_notices WHERE dedupe_key = :k", k=f"allowance.80:u1:{now:%Y-%m}")


def test_runs_with_switch_off(env, monkeypatch):
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile

    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    chain = env["chain"]
    monkeypatch.setattr("app.worker.kinds_wallet_reconcile.chain_client", lambda network: chain)
    run_wallet_reconcile({})
    chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=USD)
    result = run_wallet_reconcile({})
    assert result["status"] == "ok"
    assert result["topups"] == 1


def test_reconcile_reports_not_configured(env, monkeypatch):
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile

    result = run_wallet_reconcile({})
    assert result["status"] == "ok"
    assert result["failures"] == [{"wallet_id": env["wallet"]["id"], "error": "rpc url for base-sepolia is not set"}]


def test_notices_go_to_wallet_grant_holders(env):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="fin1", email="finance@test.com", name="Finance")
    users_repo().create(id="out1", email="outsider@test.com", name="Outsider")
    group = user_groups_repo().create(name="Finance", description="finance", created_by="test")
    group_id = group["id"] if isinstance(group, dict) else group
    user_group_members_repo().add_member("fin1", group_id, source="admin")
    resource_grants_repo().create(group_id, "wallet", "default", assigned_by="test")

    chain = env["chain"]
    _run(env)
    chain.emit("transfer_in", 2, _tx(), 0, counterparty=FUNDER, amount=USD)
    report = _run(env)

    assert report.notices_delivered >= 1
    recipients = {user for user, payload in env["sent"] if payload["kind"] == "wallet.topup"}
    assert "fin1" in recipients
    assert "out1" not in recipients
    assert "u1" not in recipients
    assert ("fin1", "Agent Wallet topped up") in env["emails"]
    assert not _rows(env, "SELECT id FROM wallet_notices WHERE delivered_at IS NULL")

    env["repo"].enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})
    _run(env)
    assert any(user == "u1" and payload["kind"] == "allowance.100" for user, payload in env["sent"])


def test_first_scan_starts_before_wallet_creation(env):
    from src.wallet.reconcile import CLOCK_SKEW_MARGIN_S, _initial_cursor

    chain = env["chain"]
    created = int(env["wallet"]["created_at"].timestamp())
    for number in range(401):
        chain.add_block(number, timestamp=created - 600 + 2 * number)
    finalized = chain.finalized_block()
    assert finalized.timestamp > created

    start = _initial_cursor(chain, finalized, env["wallet"]["created_at"])
    assert start.timestamp <= created - CLOCK_SKEW_MARGIN_S
    assert start.number < 300

    purchase = _signed(env, amount=USD)
    tx = _tx()
    chain.emit("authorization_used", 300, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", 300, tx, 1, counterparty=PAY_TO, amount=USD)
    report = _run(env)

    assert report.settled == 1
    assert env["repo"].get_purchase(purchase["id"])["state"] == "settled"
    assert _wallet(env)["scan_cursor_block"] == 400


def test_transfer_between_two_scanned_wallets_is_journaled_on_both_sides(env):
    chain = env["chain"]
    _signed(env)
    _run(env)
    old = env["wallet"]
    new_address = "0x4444444444444444444444444444444444444444"
    new = env["repo"].create_wallet(new_address, "base-sepolia", USDC)
    _run(env)
    assert {w["id"] for w in env["repo"].wallets_to_scan()} == {old["id"], new["id"]}

    tx = _tx()
    chain.emit("transfer_out", 5, tx, 0, counterparty=new_address, amount=4 * USD, address=ADDR)
    chain.emit("transfer_in", 5, tx, 0, counterparty=ADDR, amount=4 * USD, address=new_address)
    _run(env)
    _run(env)

    events = _rows(env, "SELECT wallet_id, kind FROM wallet_chain_events WHERE tx_hash = :t", t=tx)
    assert sorted((e["wallet_id"], e["kind"]) for e in events) == sorted(
        [(old["id"], "transfer_out"), (new["id"], "transfer_in")]
    )
    journal = _rows(
        env,
        "SELECT j.account, j.amount_atomic, j.kind FROM wallet_journal j"
        " JOIN wallet_chain_events e ON e.id = j.chain_event_id WHERE e.tx_hash = :t",
        t=tx,
    )
    assert sorted((j["account"], j["amount_atomic"], j["kind"]) for j in journal) == sorted(
        [
            (f"wallet:{old['id']}", -4 * USD, "outflow_unexplained"),
            ("unexplained", 4 * USD, "outflow_unexplained"),
            ("funding", -4 * USD, "topup"),
            (f"wallet:{new['id']}", 4 * USD, "topup"),
        ]
    )


def test_reinstalled_key_settles_the_old_rows_purchase_without_an_unexplained_outflow(env):
    chain = env["chain"]
    _run(env)
    purchase = _signed(env, amount=2 * USD)
    old = env["wallet"]
    new = env["repo"].create_wallet(ADDR, "base-sepolia", USDC)
    _run(env)
    assert {w["id"] for w in env["repo"].wallets_to_scan()} == {old["id"], new["id"]}

    topup_tx = _tx()
    chain.emit("transfer_in", 5, topup_tx, 0, counterparty=FUNDER, amount=7 * USD)
    tx = _tx()
    chain.emit("authorization_used", 6, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", 6, tx, 1, counterparty=PAY_TO, amount=2 * USD)
    reports = [_run(env), _run(env)]

    assert env["repo"].get_purchase(purchase["id"])["state"] == "settled"
    assert sum(r.unexplained for r in reports) == 0
    assert not _rows(env, "SELECT * FROM wallet_journal WHERE kind = 'outflow_unexplained'")
    assert not _notices(env, "wallet.outflow_unexplained:")
    assert sum(r.topups for r in reports) == 1
    topups = _rows(env, "SELECT account, amount_atomic FROM wallet_journal WHERE kind = 'topup'")
    assert sorted(j["amount_atomic"] for j in topups) == [-7 * USD, 7 * USD]
    assert len(_notices(env, "wallet.topup:")) == 1
    purchase_journal = _rows(env, "SELECT account, amount_atomic FROM wallet_journal WHERE kind = 'purchase'")
    assert sorted(j["amount_atomic"] for j in purchase_journal) == [-2 * USD, 2 * USD]


def test_reinstalled_key_new_row_resolves_its_own_purchase(env):
    chain = env["chain"]
    _run(env)
    old_purchase = _signed(env, amount=USD)
    new = env["repo"].create_wallet(ADDR, "base-sepolia", USDC)
    env["mandate"] = env["repo"].create_mandate(
        wallet_id=new["id"],
        funding_user_id="u1",
        agent_id="a1",
        session_id="s1",
        task="research the market",
        amount_atomic=50 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    env["wallet"] = new
    new_purchase = _signed(env, amount=3 * USD)
    _run(env)

    tx = _tx()
    chain.emit("authorization_used", 5, tx, 0, nonce=new_purchase["nonce"])
    chain.emit("transfer_out", 5, tx, 1, counterparty=PAY_TO, amount=3 * USD)
    reports = [_run(env), _run(env)]

    assert env["repo"].get_purchase(new_purchase["id"])["state"] == "settled"
    assert env["repo"].get_purchase(old_purchase["id"])["state"] == "signed"
    assert sum(r.unexplained for r in reports) == 0
    assert not _rows(env, "SELECT * FROM wallet_journal WHERE kind = 'outflow_unexplained'")


def test_notice_delivery_failure_does_not_fail_the_job(env, monkeypatch):
    chain = env["chain"]
    _run(env)
    purchase = _signed(env)
    tx = _tx()
    chain.emit("authorization_used", 5, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", 5, tx, 1, counterparty=PAY_TO, amount=USD)
    env["repo"].enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})

    def broken(user, payload):
        raise RuntimeError("notification bus down")

    monkeypatch.setattr("app.notifications.publish_notification", broken)
    report = _run(env)

    assert _rows(env, "SELECT state FROM wallet_purchases WHERE id = :i", i=purchase["id"])[0]["state"] == "settled"
    assert any(f["error"] == "notice_delivery_failed" for f in report.failures)


def test_overlapping_runs_never_send_a_notice_twice(env):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})
    stale = repo.undelivered_notices(100)

    class Overlapping:
        def __getattr__(self, name):
            return getattr(repo, name)

        def undelivered_notices(self, limit):
            return stale

    assert deliver_pending(Overlapping()) == (1, 0)
    assert deliver_pending(Overlapping()) == (0, 0)
    assert len([1 for user, payload in env["sent"] if payload["kind"] == "allowance.100"]) == 1
    assert len(env["emails"]) == 1


def test_one_failing_notice_does_not_drop_the_rest(env, monkeypatch):
    from src.repositories import users_repo
    from src.wallet.notices import deliver_pending

    users_repo().create(id="u2", email="u2@test.com", name="U2")
    users_repo().create(id="u3", email="u3@test.com", name="U3")
    repo = env["repo"]
    for user in ("u1", "u2", "u3"):
        repo.enqueue_notice(f"allowance.100:{user}:2026-10", "allowance.100", {"user_id": user}, {"window": "2026-10"})
    real = env["sent"].append
    calls: list[str] = []

    def flaky(user, payload):
        calls.append(user)
        if len(calls) == 1:
            raise RuntimeError("notification bus hiccup")
        real((user, payload))

    monkeypatch.setattr("app.notifications.publish_notification", flaky)
    assert deliver_pending(repo) == (2, 1)
    assert len(calls) == 3
    assert len(env["emails"]) == 2
    pending = repo.undelivered_notices(100)
    assert [(n["recipients"]["user_id"], n["attempts"], n["claimed_at"]) for n in pending] == [("u1", 1, None)]


def test_failed_publish_is_retried_on_the_next_run(env, monkeypatch):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})

    def broken(user, payload):
        raise RuntimeError("notification bus down")

    monkeypatch.setattr("app.notifications.publish_notification", broken)
    assert deliver_pending(repo) == (0, 1)
    assert env["emails"] == []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload: env["sent"].append((user, payload))
    )
    assert deliver_pending(repo) == (1, 0)
    assert [user for user, payload in env["sent"] if payload["kind"] == "allowance.100"] == ["u1"]
    assert not _rows(env, "SELECT id FROM wallet_notices WHERE delivered_at IS NULL")


def test_notice_gives_up_after_max_attempts(env, monkeypatch):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})

    def broken(user, payload):
        raise RuntimeError("notification bus down")

    monkeypatch.setattr("app.notifications.publish_notification", broken)
    for _ in range(5):
        assert deliver_pending(repo) == (0, 1)
    assert deliver_pending(repo) == (0, 0)
    row = _rows(env, "SELECT attempts, delivered_at FROM wallet_notices")[0]
    assert (row["attempts"], row["delivered_at"]) == (5, None)


def test_one_failing_recipient_does_not_skip_the_others(env, monkeypatch):
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo
    from src.wallet.notices import deliver_pending

    users_repo().create(id="fin1", email="fin1@test.com", name="Fin1")
    users_repo().create(id="fin2", email="fin2@test.com", name="Fin2")
    group = user_groups_repo().create(name="Finance", description="finance", created_by="test")
    group_id = group["id"] if isinstance(group, dict) else group
    user_group_members_repo().add_member("fin1", group_id, source="admin")
    user_group_members_repo().add_member("fin2", group_id, source="admin")
    resource_grants_repo().create(group_id, "wallet", "default", assigned_by="test")
    repo = env["repo"]
    repo.enqueue_notice("wallet.topup:x", "wallet.topup", {"grant": "wallet"}, {"amount_atomic": USD})
    attempted: list[str] = []

    def flaky(user, payload):
        attempted.append(user)
        if user == "fin1":
            raise RuntimeError("socket closed")
        env["sent"].append((user, payload))

    monkeypatch.setattr("app.notifications.publish_notification", flaky)
    assert deliver_pending(repo) == (0, 1)
    assert {"fin1", "fin2"} <= set(attempted)
    assert ("fin2", "Agent Wallet topped up") in env["emails"]
    assert ("fin1", "Agent Wallet topped up") not in env["emails"]
    assert _rows(env, "SELECT attempts FROM wallet_notices")[0]["attempts"] == 1


def test_email_failure_is_retried_without_duplicating_in_app(env, monkeypatch):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})

    state = {"fail": True}

    def flaky_email(user, subject, text, html_body):
        if state["fail"]:
            raise RuntimeError("smtp down")
        env["emails"].append((user["id"], subject))
        return True

    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", flaky_email)
    assert deliver_pending(repo) == (0, 1)
    assert len(env["sent"]) == 1
    state["fail"] = False
    assert deliver_pending(repo) == (1, 0)
    assert len(env["sent"]) == 1
    assert [user for user, _ in env["emails"]] == ["u1"]


def test_crash_between_delivery_record_and_email_sends_only_the_missing_email(env, monkeypatch):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})
    real_email = "src.artifacts.share_notify.send_user_email"

    def crash(user, subject, text, html_body):
        raise KeyboardInterrupt

    monkeypatch.setattr(real_email, crash)
    with pytest.raises(KeyboardInterrupt):
        deliver_pending(repo)
    assert len(env["sent"]) == 1
    assert env["emails"] == []
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallet_notices SET claimed_at = CURRENT_TIMESTAMP - INTERVAL '11 minutes'"))
    monkeypatch.setattr(
        real_email, lambda user, subject, text, html_body: env["emails"].append((user["id"], subject)) or True
    )
    assert deliver_pending(repo) == (1, 0)
    assert len(env["sent"]) == 1
    assert [user for user, _ in env["emails"]] == ["u1"]


def test_notice_completes_on_in_app_alone_when_smtp_is_not_configured(env, monkeypatch):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: False)
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})
    assert deliver_pending(repo) == (1, 0)
    assert len(env["sent"]) == 1
    assert env["emails"] == []


def test_a_leased_notice_is_not_sent_by_an_overlapping_run(env):
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    repo.enqueue_notice("allowance.100:u1:2026-10", "allowance.100", {"user_id": "u1"}, {"window": "2026-10"})
    stale = repo.undelivered_notices(100)
    assert repo.claim_notice(stale[0]["id"])

    class Overlapping:
        def __getattr__(self, name):
            return getattr(repo, name)

        def undelivered_notices(self, limit):
            return stale

    assert deliver_pending(Overlapping()) == (0, 0)
    assert deliver_pending(repo) == (0, 0)
    assert env["sent"] == []
    with env["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE wallet_notices SET claimed_at = CURRENT_TIMESTAMP - INTERVAL '11 minutes'"))
    assert deliver_pending(repo) == (1, 0)
    assert len(env["sent"]) == 1


def test_retry_reaches_only_recipients_not_yet_delivered(env, monkeypatch):
    from src.wallet import notices
    from src.wallet.notices import deliver_pending

    repo = env["repo"]
    holders = {"u1": {"id": "u1", "email": "u1@test.com"}, "u2": {"id": "u2", "email": "u2@test.com"}}
    monkeypatch.setattr(notices, "_grant_holders", lambda: holders)
    repo.enqueue_notice("wallet.topup:retry", "wallet.topup", {"grant": "wallet"}, {"amount_atomic": USD})
    real = env["sent"].append
    state = {"fail": True}

    def flaky(user, payload):
        if user == "u2" and state["fail"]:
            raise RuntimeError("notification bus hiccup")
        real((user, payload))

    monkeypatch.setattr("app.notifications.publish_notification", flaky)
    assert deliver_pending(repo) == (0, 1)
    state["fail"] = False
    assert deliver_pending(repo) == (1, 0)
    assert sorted(user for user, _ in env["sent"]) == ["u1", "u2"]
    assert sorted(user for user, _ in env["emails"]) == ["u1", "u2"]


def test_reconciler_checks_chain_id_8453_for_a_base_wallet(env):
    from src.wallet.networks import network_for

    base = network_for("base")
    wallet = env["repo"].create_wallet(ADDR, base.key, base.usdc)
    env["chain"].chain_id_value = base.chain_id
    report = _run(env)
    row = _rows(env, "SELECT * FROM wallets WHERE id = :i", i=wallet["id"])[0]
    assert report.halted_wallets == 0
    assert report.failures == []
    assert row["scan_halted_reason"] is None

    env["chain"].chain_id_value = 84532
    report = _run(env)
    row = _rows(env, "SELECT * FROM wallets WHERE id = :i", i=wallet["id"])[0]
    assert row["scan_halted_reason"] is None
    assert {"wallet_id": wallet["id"], "error": "RPC for base points at chain 84532"} in report.failures


class CappedRpc:
    def __init__(self, finalized, cap=None, refusal=(413, -32614, "eth_getLogs is limited to a 500 range")):
        self.finalized = finalized
        self.cap = cap
        self.refusal = refusal
        self.failing_status = None
        self.log_ranges: list[tuple[int, int]] = []

    def client(self):
        import httpx

        from src.wallet.chain import ChainClient

        return ChainClient("https://rpc.example", transport=httpx.MockTransport(self._handle))

    def _block(self, number):
        return {
            "number": hex(number),
            "hash": "0x" + f"{number:064x}",
            "parentHash": "0x" + f"{max(number - 1, 0):064x}",
            "timestamp": "0x0",
        }

    def _handle(self, request):
        import json

        import httpx
        from eth_abi import encode

        body = json.loads(request.content)
        method, params = body["method"], body["params"]

        def ok(result):
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

        if method == "eth_chainId":
            return ok(hex(84532))
        if method == "eth_getBlockByNumber":
            tag = params[0]
            return ok(self._block(self.finalized if tag == "finalized" else int(tag, 16)))
        if method == "eth_call":
            return ok("0x" + encode(["uint256"], [10**12]).hex())
        if method == "eth_getLogs":
            start, end = int(params[0]["fromBlock"], 16), int(params[0]["toBlock"], 16)
            self.log_ranges.append((start, end))
            if self.failing_status is not None:
                return httpx.Response(self.failing_status, text="unavailable")
            if self.cap is not None and end - start + 1 > self.cap:
                status, code, message = self.refusal
                return httpx.Response(
                    status, json={"jsonrpc": "2.0", "id": body["id"], "error": {"code": code, "message": message}}
                )
            return ok([])
        raise AssertionError(method)


def _run_rpc(rpc, now=None):
    from src.wallet.reconcile import reconcile_once

    return reconcile_once(now or datetime.now(UTC), lambda network: rpc.client())


def test_a_provider_capping_at_500_blocks_still_advances(env):
    rpc = CappedRpc(finalized=1_000, cap=500)
    _run_rpc(rpc)
    assert _wallet(env)["scan_cursor_block"] == 1_000
    rpc.finalized = 1_000 + 1_200
    report = _run_rpc(rpc)
    assert report.failures == []
    assert _wallet(env)["scan_cursor_block"] == 2_200
    assert max(end - start + 1 for start, end in rpc.log_ranges) <= 500


def test_a_provider_capping_at_10_blocks_is_found_by_halving(env):
    rpc = CappedRpc(finalized=1_000, cap=10, refusal=(400, -32600, "up to a 10 block range"))
    _run_rpc(rpc)
    rpc.finalized = 1_000 + 50
    report = _run_rpc(rpc)
    assert report.failures == []
    assert _wallet(env)["scan_cursor_block"] == 1_050
    assert _wallet(env)["scan_failure"] is None


def test_a_provider_refusing_even_one_block_is_reported_as_a_range_refusal(env):
    rpc = CappedRpc(finalized=1_000, cap=0)
    _run_rpc(rpc)
    rpc.finalized = 1_100
    report = _run_rpc(rpc)
    assert [f["wallet_id"] for f in report.failures] == [env["wallet"]["id"]]
    assert _wallet(env)["scan_cursor_block"] == 1_000
    assert _wallet(env)["scan_failure"] == "provider_refused_range"


def test_a_genuine_provider_outage_is_not_retried_with_smaller_ranges(env):
    rpc = CappedRpc(finalized=1_000)
    _run_rpc(rpc)
    rpc.finalized = 1_100
    rpc.failing_status = 503
    rpc.log_ranges.clear()
    now = datetime.now(UTC)
    report = _run_rpc(rpc, now=now)
    assert report.failures == [{"wallet_id": env["wallet"]["id"], "error": "eth_getLogs: HTTP 503"}]
    assert len(rpc.log_ranges) == 1
    wallet = _wallet(env)
    assert wallet["scan_failure"] == "provider_unavailable"
    assert wallet["scan_failure_detail"] == "eth_getLogs: HTTP 503"
    assert wallet["scan_failed_at"] == now

    rpc.failing_status = None
    assert _run_rpc(rpc).failures == []
    wallet = _wallet(env)
    assert wallet["scan_failure"] is None
    assert wallet["scan_failure_detail"] is None
    assert wallet["scan_failed_at"] is None


def test_a_provider_too_small_to_catch_up_is_capacity_insufficient_but_keeps_progress(env):
    rpc = CappedRpc(finalized=1_000, cap=1)
    _run_rpc(rpc)
    rpc.finalized = 1_100
    report = _run_rpc(rpc)
    assert [f["wallet_id"] for f in report.failures] == [env["wallet"]["id"]]
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == 1_010
    assert wallet["scan_failure"] == "provider_capacity_insufficient"


def test_failed_at_keeps_the_first_failure_of_a_streak(env):
    rpc = CappedRpc(finalized=1_000)
    _run_rpc(rpc)
    rpc.finalized = 1_100
    rpc.failing_status = 503
    first = datetime.now(UTC)
    _run_rpc(rpc, now=first)
    _run_rpc(rpc, now=first + timedelta(minutes=5))
    assert _wallet(env)["scan_failed_at"] == first


def test_a_failure_is_not_recorded_over_a_cursor_another_run_moved(env):
    env["repo"].record_scan_failure(env["wallet"]["id"], "provider_unavailable", datetime.now(UTC), 999, "0xdead")
    assert _wallet(env)["scan_failure"] is None


def test_settlement_runs_from_windows_committed_before_a_provider_failure(env, monkeypatch):
    from src.wallet import reconcile

    monkeypatch.setattr(reconcile, "MAX_SCAN_BLOCKS", 5)
    chain = env["chain"]
    _run(env)
    start = _wallet(env)["scan_cursor_block"]
    purchase = _signed(env)
    tx = _tx()
    chain.emit("authorization_used", start + 2, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", start + 2, tx, 1, counterparty=PAY_TO, amount=USD)
    for number in range(start + 1, start + 21):
        if number not in chain.blocks:
            chain.add_block(number)
    real_events = chain.events
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise reconcile.ChainUnavailable("eth_getLogs: HTTPStatusError")
        return real_events(*args, **kwargs)

    monkeypatch.setattr(chain, "events", flaky)
    report = _run(env)
    assert report.settled == 1
    assert env["repo"].get_purchase(purchase["id"])["state"] == "settled"
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == start + 5
    assert wallet["scan_failure"] == "provider_unavailable"


def test_a_concurrent_cursor_move_is_contention_not_a_provider_failure(env, monkeypatch):
    chain = env["chain"]
    _run(env)
    chain.add_block(chain.finalized + 3)
    monkeypatch.setattr(type(env["repo"]), "ingest_scan", lambda self, **kwargs: None)
    report = _run(env)
    assert report.failures == [{"wallet_id": env["wallet"]["id"], "error": "scan cursor moved concurrently"}]
    assert _wallet(env)["scan_failure"] is None


def test_a_cursor_far_behind_catches_up_across_runs(env):
    rpc = CappedRpc(finalized=1_000, cap=500)
    _run_rpc(rpc)
    rpc.finalized = 1_000 + 34_544
    runs = 0
    while _wallet(env)["scan_cursor_block"] < rpc.finalized:
        assert _run_rpc(rpc).failures == []
        runs += 1
        assert runs <= 7
    assert runs == 7


def test_a_bounded_catch_up_after_a_range_refusal_is_not_a_failure(env):
    rpc = CappedRpc(finalized=1_000, cap=250)
    _run_rpc(rpc)
    rpc.finalized = 1_000 + 10_000
    report = _run_rpc(rpc)
    assert report.failures == []
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == 1_000 + 2_500
    assert wallet["scan_failure"] is None


def _fail_events_after_first_window(monkeypatch, chain):
    from src.wallet import reconcile

    real_events = chain.events
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise reconcile.ChainUnavailable("eth_getLogs: HTTPStatusError")
        return real_events(*args, **kwargs)

    monkeypatch.setattr(chain, "events", flaky)
    return calls


def test_partial_progress_does_not_restart_a_failure_streak(env, monkeypatch):
    from src.wallet import reconcile

    monkeypatch.setattr(reconcile, "MAX_SCAN_BLOCKS", 5)
    chain = env["chain"]
    _run(env)
    start = _wallet(env)["scan_cursor_block"]
    for number in range(start + 1, start + 41):
        if number not in chain.blocks:
            chain.add_block(number)
    first = datetime.now(UTC)
    calls = _fail_events_after_first_window(monkeypatch, chain)
    _run(env, now=first)
    calls.clear()
    _run(env, now=first + timedelta(minutes=1))
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == start + 10
    assert wallet["scan_failure"] == "provider_unavailable"
    assert wallet["scan_failed_at"] == first


def test_an_ingest_error_after_a_committed_window_records_the_failure(env, monkeypatch):
    from src.wallet import reconcile

    monkeypatch.setattr(reconcile, "MAX_SCAN_BLOCKS", 5)
    chain = env["chain"]
    _run(env)
    start = _wallet(env)["scan_cursor_block"]
    for number in range(start + 1, start + 21):
        if number not in chain.blocks:
            chain.add_block(number)
    real_ingest = type(env["repo"]).ingest_scan
    calls = []

    def flaky(self, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise RuntimeError("database went away")
        return real_ingest(self, **kwargs)

    monkeypatch.setattr(type(env["repo"]), "ingest_scan", flaky)
    report = _run(env)
    assert [f["wallet_id"] for f in report.failures] == [env["wallet"]["id"]]
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == start + 5
    assert wallet["scan_failure"] == "other"


def test_a_failed_receipt_lookup_after_catching_up_is_recorded(env, monkeypatch):
    chain = env["chain"]
    _run(env)
    start = _wallet(env)["scan_cursor_block"]
    purchase = _signed(env)
    tx = _tx()
    chain.emit("authorization_used", start + 1, tx, 0, nonce=purchase["nonce"])
    chain.emit("transfer_out", start + 1, tx, 1, counterparty=PAY_TO, amount=USD)

    def receipt_down(tx_hash):
        raise reconcile_chain_unavailable("eth_getTransactionReceipt: HTTPStatusError")

    from src.wallet.chain import ChainUnavailable as reconcile_chain_unavailable

    monkeypatch.setattr(chain, "receipt_ok", receipt_down)
    report = _run(env)
    assert [f["wallet_id"] for f in report.failures] == [env["wallet"]["id"]]
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] >= start + 1
    assert wallet["scan_failure"] == "provider_unavailable"
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"


def test_a_failure_from_a_run_older_than_a_successful_check_is_not_recorded(env):
    _run(env)
    _run(env)
    wallet = _wallet(env)
    older = wallet["scan_checked_at"] - timedelta(seconds=30)
    assert not env["repo"].record_scan_failure(
        wallet["id"], "provider_unavailable", older, wallet["scan_cursor_block"], wallet["scan_cursor_hash"]
    )
    assert _wallet(env)["scan_failure"] is None


def _grow(chain, count, start=0, seconds_per_block=10):
    for number in range(start + 1, start + count + 1):
        chain.add_block(number, timestamp=seconds_per_block * number)


def _mark_failed(env, wallet_id, code="provider_rate_limited", detail="eth_getLogs: HTTP 429"):
    wallet = _rows(env, "SELECT * FROM wallets WHERE id = :i", i=wallet_id)[0]
    assert env["repo"].record_scan_failure(
        wallet_id, code, datetime.now(UTC), wallet["scan_cursor_block"], wallet["scan_cursor_hash"], detail
    )


def _chain_event_rows(env, tx):
    return _rows(env, "SELECT * FROM wallet_chain_events WHERE tx_hash = :t", t=tx)


def test_repository_stores_the_failure_detail_with_the_code_and_clears_both(env):
    _run(env)
    wallet = _wallet(env)
    now = datetime.now(UTC)
    args = (wallet["id"], "provider_rate_limited", now, wallet["scan_cursor_block"], wallet["scan_cursor_hash"])
    assert env["repo"].record_scan_failure(*args, "eth_getLogs: HTTP 429; RPC -32011; request limit reached")
    row = _wallet(env)
    assert row["scan_failure"] == "provider_rate_limited"
    assert row["scan_failure_detail"] == "eth_getLogs: HTTP 429; RPC -32011; request limit reached"
    assert env["repo"].record_scan_failure(*args, "second detail")
    row = _wallet(env)
    assert row["scan_failure_detail"] == "second detail"
    assert row["scan_failed_at"] == now
    assert env["repo"].record_scan_failure(*args)
    assert _wallet(env)["scan_failure_detail"] is None
    assert env["repo"].record_scan_failure(*args, "again")
    assert env["repo"].clear_scan_failure(wallet["id"], datetime.now(UTC))
    row = _wallet(env)
    assert (row["scan_failure"], row["scan_failure_detail"], row["scan_failed_at"]) == (None, None, None)


def test_a_rate_limited_get_logs_falls_back_to_receipts_and_clears_the_failure(env):
    chain = env["chain"]
    _run(env)
    _grow(chain, 10)
    tx = _tx()
    chain.emit("transfer_in", 5, tx, 3, counterparty=FUNDER, amount=5 * USD)
    _mark_failed(env, env["wallet"]["id"])
    chain.rate_limited = True
    report = _run(env)
    assert report.failures == []
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == 10
    assert wallet["scan_failure"] is None and wallet["scan_failure_detail"] is None
    assert chain.calls.count("events") == 1
    assert [number for number, _ in chain.receipt_calls] == list(range(1, 11))
    rows = _chain_event_rows(env, tx)
    assert [(r["kind"], r["log_index"], r["block_number"]) for r in rows] == [("transfer_in", 3, 5)]


def test_receipt_mode_scans_at_most_sixty_blocks_per_run_empty_blocks_included(env):
    chain = env["chain"]
    _run(env)
    _grow(chain, 150)
    chain.rate_limited = True
    cursors, scanned = [], []
    for _ in range(3):
        before = len(chain.receipt_calls)
        report = _run(env)
        assert report.failures == []
        scanned.append(len(chain.receipt_calls) - before)
        cursors.append(_wallet(env)["scan_cursor_block"])
    assert scanned == [60, 60, 30]
    assert cursors == [60, 120, 150]
    assert chain.calls.count("events") == 3
    assert _wallet(env)["scan_failure"] is None


def test_the_receipt_budget_is_shared_by_every_wallet_of_a_run(env):
    chain = env["chain"]
    _signed(env)
    _run(env)
    old = env["wallet"]
    new = env["repo"].create_wallet("0x4444444444444444444444444444444444444444", "base-sepolia", USDC)
    _run(env)
    _grow(chain, 100)
    chain.rate_limited = True
    _mark_failed(env, old["id"])
    _mark_failed(env, new["id"])
    chain.receipt_calls.clear()
    report = _run(env)
    assert [f["wallet_id"] for f in report.failures] == [new["id"]]
    rows = {r["id"]: r for r in _rows(env, "SELECT * FROM wallets")}
    assert rows[old["id"]]["scan_cursor_block"] == 60
    assert rows[new["id"]]["scan_cursor_block"] == 0
    assert rows[old["id"]]["scan_failure"] is None
    assert rows[new["id"]]["scan_failure"] == "provider_rate_limited"
    assert len(chain.receipt_calls) == 60
    assert chain.calls.count("events") == 1


def test_a_rate_limited_scan_that_cannot_start_receipts_records_the_rate_limit(env):
    chain = env["chain"]
    _run(env)
    _grow(chain, 20)
    assert _wallet(env)["scan_failure"] is None
    chain.rate_limited = True

    class Clock:
        now = 1000.0

        def __call__(self):
            self.now += 40
            return self.now

    report = _run(env, clock=Clock())
    assert [f["wallet_id"] for f in report.failures] == [env["wallet"]["id"]]
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == 0
    assert wallet["scan_failure"] == "provider_rate_limited"
    assert "429" in wallet["scan_failure_detail"]
    assert chain.receipt_calls == []


def test_the_receipt_time_budget_stops_new_blocks_and_bounds_each_request(env):
    chain = env["chain"]
    _run(env)
    _grow(chain, 20)
    chain.rate_limited = True

    class Clock:
        now = 1000.0

        def __call__(self):
            return self.now

    clock = Clock()

    def slow_block(number):
        clock.now += 10

    chain.on_receipt = slow_block
    report = _run(env, clock=clock)
    assert report.failures == []
    assert _wallet(env)["scan_cursor_block"] == 4
    assert chain.receipt_calls == [(1, 15.0), (2, 15.0), (3, 15.0), (4, 5.0)]
    assert _wallet(env)["scan_failure"] is None


def test_a_receipt_failure_keeps_earlier_blocks_and_records_its_own_detail(env):
    from src.wallet.chain import ChainUnavailable

    chain = env["chain"]
    _run(env)
    _grow(chain, 10)
    tx_before, tx_after = _tx(), _tx()
    chain.emit("transfer_in", 3, tx_before, 0, counterparty=FUNDER, amount=USD)
    chain.emit("transfer_in", 6, tx_after, 0, counterparty=FUNDER, amount=USD)
    chain.rate_limited = True
    chain.receipt_failure_at = 5
    chain.receipt_error = ChainUnavailable(method="eth_getBlockReceipts", http_status=503, detail="upstream down")
    now = datetime.now(UTC)
    report = _run(env, now=now)
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == 4
    assert wallet["scan_cursor_hash"] == chain.blocks[4].hash
    assert wallet["scan_failure"] == "provider_unavailable"
    assert wallet["scan_failure_detail"] == "eth_getBlockReceipts: HTTP 503; upstream down"
    assert "eth_getLogs" not in wallet["scan_failure_detail"]
    assert report.failures == [{"wallet_id": wallet["id"], "error": wallet["scan_failure_detail"]}]
    assert [number for number, _ in chain.receipt_calls] == [1, 2, 3, 4, 5]
    assert len(_chain_event_rows(env, tx_before)) == 1
    assert _chain_event_rows(env, tx_after) == []


def test_receipts_that_are_rate_limited_too_record_the_rate_limit(env):
    from src.wallet.chain import ChainRateLimited

    chain = env["chain"]
    _run(env)
    _grow(chain, 5)
    chain.rate_limited = True
    chain.receipt_failure_at = 1
    chain.receipt_error = ChainRateLimited(method="eth_getBlockReceipts", http_status=429)
    _run(env)
    wallet = _wallet(env)
    assert wallet["scan_cursor_block"] == 0
    assert wallet["scan_failure"] == "provider_rate_limited"
    assert wallet["scan_failure_detail"] == "eth_getBlockReceipts: HTTP 429"


def test_switching_between_receipts_and_get_logs_never_posts_an_event_twice(env):
    chain = env["chain"]
    _run(env)
    start = _wallet(env)
    _grow(chain, 10)
    tx = _tx()
    chain.emit("transfer_in", 5, tx, 3, counterparty=FUNDER, amount=2 * USD)
    chain.rate_limited = True
    _run(env)
    assert _wallet(env)["scan_cursor_block"] == 10
    with env["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE wallets SET scan_cursor_block = :b, scan_cursor_hash = :h WHERE id = :i"),
            {"b": start["scan_cursor_block"], "h": start["scan_cursor_hash"], "i": start["id"]},
        )
    chain.rate_limited = False
    chain.calls.clear()
    report = _run(env)
    assert report.failures == []
    assert "events" in chain.calls
    assert _wallet(env)["scan_cursor_block"] == 10
    assert len(_chain_event_rows(env, tx)) == 1
    postings = _rows(
        env,
        "SELECT j.* FROM wallet_journal j JOIN wallet_chain_events e ON e.id = j.chain_event_id WHERE e.tx_hash = :t",
        t=tx,
    )
    assert len(postings) == 2


def test_a_concurrent_cursor_move_in_receipt_mode_is_still_contention(env, monkeypatch):
    chain = env["chain"]
    _run(env)
    _grow(chain, 5)
    chain.rate_limited = True
    monkeypatch.setattr(type(env["repo"]), "ingest_scan", lambda self, **kwargs: None)
    report = _run(env)
    assert report.failures == [{"wallet_id": env["wallet"]["id"], "error": "scan cursor moved concurrently"}]
    assert _wallet(env)["scan_failure"] is None


def test_an_early_stop_does_not_expire_a_purchase_the_cursor_has_not_reached(env):
    chain = env["chain"]
    _run(env)
    _grow(chain, 100)
    purchase = _signed(env, valid_before=datetime.fromtimestamp(800, UTC))
    chain.rate_limited = True
    _run(env)
    assert _wallet(env)["scan_cursor_block"] == 60
    assert env["repo"].get_purchase(purchase["id"])["state"] == "signed"
    _run(env)
    assert _wallet(env)["scan_cursor_block"] == 100
    released = env["repo"].get_purchase(purchase["id"])
    assert (released["state"], released["refusal"]) == ("released", "expired_unused")


def test_a_plain_outage_in_get_logs_mode_never_switches_to_receipts(env):
    chain = env["chain"]
    _run(env)
    _grow(chain, 5)
    chain.unavailable = True
    _run(env)
    assert chain.receipt_calls == []


class RateLimitedRpc(CappedRpc):
    def __init__(self, finalized, limit_on_call):
        super().__init__(finalized)
        self.limit_on_call = limit_on_call
        self.receipt_blocks: list[int] = []

    def _block(self, number):
        return {**super()._block(number), "transactions": []}

    def _handle(self, request):
        import json

        import httpx

        body = json.loads(request.content)
        if body["method"] == "eth_getBlockReceipts":
            self.receipt_blocks.append(int(body["params"][0], 16))
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": []})
        if body["method"] == "eth_getLogs" and len(self.log_ranges) + 1 >= self.limit_on_call:
            self.log_ranges.append((int(body["params"][0]["fromBlock"], 16), int(body["params"][0]["toBlock"], 16)))
            return httpx.Response(
                429,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "error": {"code": -32011, "message": "request limit reached"},
                },
                headers={"x-ratelimit-remaining": "0"},
            )
        return super()._handle(request)


def test_the_real_client_falls_back_to_receipts_whichever_get_logs_call_is_rate_limited(env):
    for limited_call in (1, 2, 3):
        rpc = RateLimitedRpc(finalized=1_000, limit_on_call=limited_call)
        _run_rpc(rpc)
        wallet_start = _wallet(env)["scan_cursor_block"]
        rpc.finalized = wallet_start + 8
        rpc.log_ranges.clear()
        report = _run_rpc(rpc)
        assert report.failures == []
        assert len(rpc.log_ranges) == limited_call
        assert rpc.receipt_blocks == list(range(wallet_start + 1, wallet_start + 9))
        assert _wallet(env)["scan_cursor_block"] == wallet_start + 8
        assert _wallet(env)["scan_failure"] is None
