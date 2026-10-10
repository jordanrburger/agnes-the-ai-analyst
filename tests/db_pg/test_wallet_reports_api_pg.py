from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from src.wallet.limits import ReservationSettings
from tests.wallet.fake_chain import FakeChain

API = "/api/v1/wallet/finance"
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
USD = 1_000_000
SETTINGS = ReservationSettings(duplicate_window_s=600, max_purchase_atomic=1000 * USD, reserved_lease_s=60)
JAN = datetime(2026, 1, 1, tzinfo=UTC)
FEB = datetime(2026, 2, 1, tzinfo=UTC)
PERIOD = {"since": JAN.isoformat(), "until": FEB.isoformat()}


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
        wallet_repo,
    )

    users_repo().create(id="fin1", email="fin@test.com", name="Fin")
    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    users_repo().create(id="owner1", email="owner@test.com", name="Owner")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)["id"]
    for uid in ("fin1", "reader1", "owner1"):
        user_group_members_repo().add_member(uid, everyone, source="system_seed")
    for name, uid, grant in (("finance", "fin1", "default"), ("controllers", "reader1", "finance-read")):
        group = user_groups_repo().create(name=name, created_by="admin1")
        user_group_members_repo().add_member(uid, group["id"], source="admin", added_by="admin1")
        resource_grants_repo().create(
            group_id=group["id"], resource_type="wallet", resource_id=grant, assigned_by="admin1"
        )
    repo = wallet_repo()
    wallet = repo.create_wallet(ADDR, "base-sepolia", ASSET)
    merchant, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", "a1")
    repo.upsert_allowance("owner1", 1000 * USD, 10000 * USD, False, "admin1")
    mandate = repo.create_mandate(
        wallet_id=wallet["id"],
        funding_user_id="owner1",
        agent_id="a1",
        session_id=None,
        task="research",
        amount_atomic=5000 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    return {
        "client": client,
        "repo": repo,
        "wallet": wallet,
        "merchant": merchant,
        "mandate": mandate,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "fin": {"Authorization": f"Bearer {create_access_token('fin1', 'fin@test.com')}"},
        "reader": {"Authorization": f"Bearer {create_access_token('reader1', 'reader@test.com')}"},
        "owner": {"Authorization": f"Bearer {create_access_token('owner1', 'owner@test.com')}"},
    }


@pytest.fixture
def chain(monkeypatch):
    fake = FakeChain(balances={ADDR.lower(): 42 * USD})
    monkeypatch.setattr("app.api.wallet_finance.chain_client", lambda network: fake)
    return fake


def _reserve(env, *, amount=USD, reserved_at=None):
    row, _ = env["repo"].reserve_purchase(
        wallet_id=env["wallet"]["id"],
        mandate_id=env["mandate"]["id"],
        merchant_id=env["merchant"]["id"],
        funding_user_id="owner1",
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        fields={
            "method": "GET",
            "url": "https://m.example/data",
            "request_sha256": uuid.uuid4().hex,
            "purpose": "test",
            "agent_id": "a1",
            "session_id": "s1",
            "turn_id": "t1",
        },
        now=datetime.now(UTC),
        settings=SETTINGS,
        expected_mandate_revision=None,
    )
    if reserved_at is not None:
        with env["repo"]._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE wallet_purchases SET reserved_at = :w WHERE id = :i"),
                {"w": reserved_at, "i": row["id"]},
            )
    return row


def _sign(env, purchase):
    now = datetime.now(UTC)
    env["repo"].mark_signed(
        purchase["id"], ADDR, {"sig": "0x00"}, "0x" + uuid.uuid4().hex, now + timedelta(minutes=5), now=now
    )


def _post(env, kind, amount, occurred_at, *, purchase_id=None, basis="chain", tx_hash=None):
    wallet_id = env["wallet"]["id"]
    event_id = None
    counter = {"topup": "funding", "purchase": "merchant:m1", "outflow_unexplained": "unexplained"}[kind]
    with env["repo"]._engine.begin() as conn:
        if tx_hash is not None:
            event_id = uuid.uuid4().hex
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_chain_events (id, wallet_id, chain_id, tx_hash, log_index, block_number,"
                    " block_hash, kind, purchase_id, block_time) VALUES (:i, :w, 84532, :tx, 0, 10, '0xh',"
                    " :k, :p, :bt)"
                ),
                {
                    "i": event_id,
                    "w": wallet_id,
                    "tx": tx_hash,
                    "k": "transfer_in" if kind == "topup" else "authorization_used",
                    "p": purchase_id,
                    "bt": occurred_at,
                },
            )
        group = uuid.uuid4().hex
        for account, value in ((f"wallet:{wallet_id}", amount), (counter, -amount)):
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, purchase_id,"
                    " chain_event_id, kind, occurred_at, time_basis) VALUES (:i, :g, :a, :amt, :p, :e, :k, :o, :b)"
                ),
                {
                    "i": uuid.uuid4().hex,
                    "g": group,
                    "a": account,
                    "amt": value,
                    "p": purchase_id,
                    "e": event_id,
                    "k": kind,
                    "o": occurred_at,
                    "b": basis,
                },
            )
        if kind == "purchase" and purchase_id is not None:
            conn.execute(sa.text("UPDATE wallet_purchases SET state = 'settled' WHERE id = :i"), {"i": purchase_id})


def _settle(env, purchase, occurred_at):
    _sign(env, purchase)
    _post(env, "purchase", -purchase["amount_atomic"], occurred_at, purchase_id=purchase["id"])


def _set_scan(env, *, block, checked_at, halted=None, cursor_time=None):
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE wallets SET scan_cursor_block = :b, scan_cursor_hash = '0xhash', scan_checked_at = :c,"
                " scan_halted_reason = :h, scan_cursor_time = :t WHERE id = :w"
            ),
            {"b": block, "c": checked_at, "h": halted, "t": cursor_time, "w": env["wallet"]["id"]},
        )


def _seed_period(env):
    _post(env, "topup", 100 * USD, JAN - timedelta(days=3), tx_hash="0xdep0")
    _post(env, "topup", 50 * USD, JAN + timedelta(days=2), tx_hash="0xdep1")
    in_in = _reserve(env, amount=10 * USD, reserved_at=JAN + timedelta(days=3))
    _settle(env, in_in, JAN + timedelta(days=4))
    before_in = _reserve(env, amount=7 * USD, reserved_at=JAN - timedelta(hours=1))
    _settle(env, before_in, JAN + timedelta(hours=2))
    in_after = _reserve(env, amount=3 * USD, reserved_at=FEB - timedelta(minutes=5))
    _settle(env, in_after, FEB + timedelta(minutes=5))
    still = _reserve(env, amount=2 * USD, reserved_at=JAN + timedelta(days=10))
    _sign(env, still)
    _post(env, "outflow_unexplained", -5 * USD, JAN + timedelta(days=20))


def test_reconciliation_period_identity_and_bridge(env, chain):
    _seed_period(env)
    r = env["client"].get(f"{API}/reconciliation", headers=env["reader"], params=PERIOD)
    assert r.status_code == 200, r.text
    body = r.json()
    p = body["period"]
    assert p["basis"] == "chain_date" and p["timezone"] == "UTC"
    assert p["opening_usd"] == "100"
    assert p["deposits_usd"] == "50" and p["deposit_count"] == 1
    assert p["settled_outflows_usd"] == "17" and p["settled_count"] == 2
    assert p["unexplained_outflows_usd"] == "5" and p["unexplained_count"] == 1
    assert p["adjustments_usd"] == "0"
    assert p["closing_ledger_usd"] == "128"
    bridge = p["bridge"]
    assert bridge["reserved_in_period_settled_usd"] == "10"
    assert bridge["settled_in_period_usd"] == "17"
    assert bridge["reserved_before_settled_in_usd"] == "7"
    assert bridge["reserved_in_settled_after_usd"] == "3"
    assert bridge["reserved_in_still_pending_usd"] == "2"
    assert "still_pending_as_of" not in bridge
    assert body["asset"] == "USDC" and body["network"] == "base-sepolia"


def test_reconciliation_defaults_to_current_utc_month(env, chain):
    now = datetime.now(UTC)
    body = env["client"].get(f"{API}/reconciliation", headers=env["fin"]).json()
    since = datetime.fromisoformat(body["period"]["since"])
    until = datetime.fromisoformat(body["period"]["until"])
    assert since == now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    assert until > now and until.day == 1


def test_historical_period_without_current_pending(env, chain):
    _seed_period(env)
    body = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()
    assert "pending_usd" not in body["period"]
    assert "available_usd" not in body["period"]
    current = body["current"]
    assert current["pending_usd"] == "2" and current["signed_pending_usd"] == "2"
    assert current["ledger_balance_usd"] == "125"
    assert current["available_usd"] == "123"


def test_period_discloses_recorded_basis_entries(env, chain):
    _post(env, "topup", 5 * USD, JAN + timedelta(days=1), basis="recorded")
    _post(env, "topup", 6 * USD, JAN + timedelta(days=2))
    body = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()
    assert body["period"]["recorded_basis_entries"] == 1


def test_no_journal_opening_closing_null(env, chain):
    body = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()
    assert body["period"]["opening_usd"] is None
    assert body["period"]["closing_ledger_usd"] is None
    assert body["current"]["ledger_balance_usd"] is None
    assert body["current"]["available_usd"] is None
    assert body["current"]["unreconciled_difference_usd"] is None
    assert body["current"]["ledger_unknown_reason"] == "no_journal_entries"


def test_current_chain_unknown_difference_null(env, chain):
    _post(env, "topup", 40 * USD, JAN)
    _set_scan(env, block=1, checked_at=datetime.now(UTC))
    chain.unavailable = True
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["current"]
    assert current["chain_balance_usd"] is None
    assert current["chain_error"] == "chain_unavailable"
    assert current["chain_observed_at"] is None
    assert current["unreconciled_difference_usd"] is None
    assert current["unreconciled_difference_unknown_reason"] == "chain_balance_unknown"
    assert current["ledger_balance_usd"] == "40"


def test_current_chain_has_observation_time_and_lag(env, chain):
    _post(env, "topup", 40 * USD, JAN)
    checked = datetime.now(UTC) - timedelta(hours=2)
    _set_scan(env, block=1234, checked_at=checked)
    before = datetime.now(UTC)
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["current"]
    assert current["chain_balance_usd"] == "42"
    assert current["unreconciled_difference_usd"] is None
    assert current["unreconciled_difference_unknown_reason"] == "reconciliation_not_current"
    assert datetime.fromisoformat(current["chain_observed_at"]) >= before
    assert current["reconciled_through_block"] == 1234
    assert datetime.fromisoformat(current["scan_checked_at"]) == checked
    assert current["reconciliation_status"] == "delayed"
    assert current["halted_reason"] is None


def test_uninitialized_scan_reports_no_reconciled_block(env, chain):
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"]).json()["current"]
    assert current["reconciled_through_block"] is None
    assert current["scan_checked_at"] is None


def test_halted_scan_status(env, chain):
    _set_scan(env, block=5, checked_at=datetime.now(UTC), halted="rpc_mismatch")
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"]).json()["current"]
    assert current["reconciliation_status"] == "halted"
    assert current["halted_reason"] == "rpc_mismatch"


def test_reconciliation_rejects_bad_period(env, chain):
    c = env["client"]
    r = c.get(f"{API}/reconciliation", headers=env["fin"], params={"since": FEB.isoformat(), "until": JAN.isoformat()})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_period"
    naive = c.get(f"{API}/reconciliation", headers=env["fin"], params={"since": "2026-01-01T00:00:00"})
    aware = c.get(f"{API}/reconciliation", headers=env["fin"], params={"since": "2026-01-01T00:00:00Z"})
    assert naive.status_code == 200, naive.text
    assert naive.json()["period"]["since"] == aware.json()["period"]["since"]
    ledger = c.get(f"{API}/ledger", headers=env["fin"], params={"since": "2026-01-01T00:00:00"})
    assert ledger.status_code == 200, ledger.text


def test_ledger_page_and_csv_uncapped(env, chain):
    for i in range(5):
        _post(env, "topup", (i + 1) * USD, JAN + timedelta(days=i), tx_hash=f"0xtx{i}")
    _post(env, "outflow_unexplained", -USD, JAN + timedelta(days=9), basis="recorded")
    c = env["client"]
    seen = []
    cursor = None
    while True:
        params = {**PERIOD, "limit": 2}
        if cursor:
            params["cursor"] = cursor
        r = c.get(f"{API}/ledger", headers=env["reader"], params=params)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["timezone"] == "UTC" and body["as_of"]
        seen.extend(body["entries"])
        cursor = body["next_cursor"]
        if body["last_page"]:
            assert cursor is None
            break
    assert len(seen) == 6 and len({e["id"] for e in seen}) == 6
    assert seen[0]["kind"] == "outflow_unexplained" and seen[0]["amount_usd"] == "-1"
    assert seen[0]["time_basis"] == "recorded" and seen[0]["explorer_url"] is None
    top = seen[-1]
    assert top["amount_usd"] == "1" and top["tx_hash"] == "0xtx0"
    assert top["explorer_url"] == "https://sepolia.basescan.org/tx/0xtx0"
    assert top["recorded_at"] and top["occurred_at"]

    r = c.get(f"{API}/ledger", headers=env["reader"], params={**PERIOD, "kind": "topup", "limit": 2})
    other = r.json()["next_cursor"]
    r = c.get(f"{API}/ledger", headers=env["reader"], params={**PERIOD, "limit": 2, "cursor": other})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_cursor"

    for i in range(1200):
        _post(env, "topup", USD, FEB + timedelta(seconds=i))
    r = c.get(f"{API}/ledger", headers=env["reader"], params={"format": "csv"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["x-export-as-of"]
    assert "wallet-ledger_all_now.csv" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 1206
    negative = next(row for row in rows if row["kind"] == "outflow_unexplained")
    assert negative["amount_usd"] == "-1"
    assert rows[0]["export_as_of"] == r.headers["x-export-as-of"]


def test_exposure_all_scopes_reserved_and_signed(env, chain):
    signed = _reserve(env, amount=4 * USD)
    _sign(env, signed)
    _reserve(env, amount=3 * USD)
    c = env["client"]
    wallet = c.get(f"{API}/exposure", headers=env["reader"], params={"scope": "wallet"})
    assert wallet.status_code == 200, wallet.text
    assert wallet.json()["id"] == env["wallet"]["id"]
    for scope, scope_id in (
        ("wallet", env["wallet"]["id"]),
        ("user", "owner1"),
        ("mandate", env["mandate"]["id"]),
        ("merchant", env["merchant"]["id"]),
    ):
        body = c.get(f"{API}/exposure", headers=env["reader"], params={"scope": scope, "id": scope_id}).json()
        assert body["scope"] == scope and body["id"] == scope_id
        assert body["reserved_usd"] == "3" and body["signed_usd"] == "4" and body["count"] == 2
        assert body["as_of"]
    idle = c.get(f"{API}/exposure", headers=env["reader"], params={"scope": "user", "id": "fin1"}).json()
    assert idle["reserved_usd"] == "0" and idle["count"] == 0


def test_exposure_unknown_id_404(env, chain):
    c = env["client"]
    for scope in ("wallet", "user", "mandate", "merchant"):
        r = c.get(f"{API}/exposure", headers=env["reader"], params={"scope": scope, "id": "nobody"})
        assert r.status_code == 404, scope
        assert r.json()["detail"]["code"] == "exposure_scope_not_found"


def test_exposure_deleted_user_with_pending_is_reported(env, chain):
    from src.repositories import users_repo

    _reserve(env, amount=3 * USD)
    users_repo().delete("owner1")
    body = env["client"].get(f"{API}/exposure", headers=env["reader"], params={"scope": "user", "id": "owner1"})
    assert body.status_code == 200 and body.json()["reserved_usd"] == "3"


def test_exposure_id_required(env, chain):
    r = env["client"].get(f"{API}/exposure", headers=env["fin"], params={"scope": "user"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "id_required"


def test_non_reader_403(env, chain):
    c = env["client"]
    for path in ("reconciliation", "ledger", "exposure?scope=wallet"):
        r = c.get(f"{API}/{path}", headers=env["owner"])
        assert r.status_code == 403, path
        assert r.json()["detail"]["code"] == "wallet_grant_required"
    for headers in (env["fin"], env["reader"], env["admin"]):
        assert c.get(f"{API}/reconciliation", headers=headers).status_code == 200


def test_reports_without_wallet_404(env, chain):
    env["repo"].retire_live_wallet()
    r = env["client"].get(f"{API}/reconciliation", headers=env["fin"])
    assert r.status_code == 404 and r.json()["detail"]["code"] == "wallet_not_provisioned"


def test_duckdb_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("reconciliation", "ledger", "exposure?scope=wallet"):
        r = client.get(f"{API}/{path}", headers=headers)
        assert r.status_code == 501, path
        assert r.json()["error"] == "requires_postgres_backend"


def test_period_carries_as_of_and_running_period_is_incomplete(env, chain):
    c = env["client"]
    running = c.get(f"{API}/reconciliation", headers=env["fin"]).json()["period"]
    assert running["complete"] is False and running["as_of"]
    _set_scan(env, block=50, checked_at=datetime.now(UTC), cursor_time=FEB + timedelta(hours=1))
    past = c.get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["period"]
    assert past["complete"] is True
    assert datetime.fromisoformat(past["as_of"]) > FEB
    assert datetime.fromisoformat(past["reconciled_through"]) == FEB + timedelta(hours=1)


def test_ended_period_is_incomplete_while_reconciliation_lags_behind_it(env, chain):
    c = env["client"]
    unscanned = c.get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["period"]
    assert unscanned["complete"] is False and unscanned["reconciled_through"] is None
    _set_scan(env, block=40, checked_at=datetime.now(UTC), cursor_time=FEB - timedelta(days=1))
    lagging = c.get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["period"]
    assert lagging["complete"] is False
    assert datetime.fromisoformat(lagging["reconciled_through"]) == FEB - timedelta(days=1)


def test_unreconciled_difference_is_shown_only_while_reconciliation_is_current(env, chain):
    _post(env, "topup", 40 * USD, JAN)
    _set_scan(env, block=1234, checked_at=datetime.now(UTC), cursor_time=datetime.now(UTC))
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["current"]
    assert current["reconciliation_status"] == "current"
    assert current["unreconciled_difference_usd"] == "2"
    assert current["unreconciled_difference_unknown_reason"] is None
    assert "unexplained_difference_usd" not in current
    _set_scan(env, block=1234, checked_at=datetime.now(UTC), halted="rpc_mismatch")
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["current"]
    assert current["unreconciled_difference_usd"] is None
    assert current["unreconciled_difference_unknown_reason"] == "reconciliation_not_current"


def test_unreconciled_difference_without_ledger_names_the_reason(env, chain):
    _set_scan(env, block=1234, checked_at=datetime.now(UTC))
    current = env["client"].get(f"{API}/reconciliation", headers=env["fin"]).json()["current"]
    assert current["unreconciled_difference_usd"] is None
    assert current["unreconciled_difference_unknown_reason"] == "ledger_balance_unknown"


def test_null_opening_and_closing_carry_a_reason(env, chain):
    c = env["client"]
    empty = c.get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["period"]
    assert empty["opening_unknown_reason"] == "no_journal_entries_before_bound"
    assert empty["closing_unknown_reason"] == "no_journal_entries_before_bound"
    _post(env, "topup", 50 * USD, JAN + timedelta(days=2))
    first = c.get(f"{API}/reconciliation", headers=env["fin"], params=PERIOD).json()["period"]
    assert first["opening_usd"] is None
    assert first["opening_unknown_reason"] == "no_journal_entries_before_bound"
    assert first["closing_ledger_usd"] == "50" and first["closing_unknown_reason"] is None


def test_bounds_are_normalised_to_utc(env, chain):
    c = env["client"]
    local = {"since": "2026-01-01T00:00:00+02:00", "until": "2026-02-01T00:00:00+02:00"}
    period = c.get(f"{API}/reconciliation", headers=env["fin"], params=local).json()["period"]
    assert period["since"].startswith("2025-12-31T22:00:00") and period["since"].endswith(("Z", "+00:00"))
    page = c.get(f"{API}/ledger", headers=env["fin"], params=local).json()
    assert page["applied_filters"]["since"] == "2025-12-31T22:00:00+00:00"
    r = c.get(f"{API}/ledger", headers=env["fin"], params={**local, "format": "csv"})
    assert "wallet-ledger_20251231T220000Z_20260131T220000Z.csv" in r.headers["content-disposition"]


def test_ledger_csv_requires_reader(env, chain):
    c = env["client"]
    r = c.get(f"{API}/ledger", headers=env["owner"], params={"format": "csv"})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wallet_grant_required"
    assert not r.headers["content-type"].startswith("text/csv")
    for headers in (env["reader"], env["fin"], env["admin"]):
        ok = c.get(f"{API}/ledger", headers=headers, params={"format": "csv"})
        assert ok.status_code == 200 and ok.headers["content-type"].startswith("text/csv")


def test_chain_read_failure_of_any_kind_is_reported_not_raised(env, chain, monkeypatch):
    def broken(network):
        raise RuntimeError("decode failure")

    monkeypatch.setattr("app.api.wallet_finance.chain_client", broken)
    r = env["client"].get(f"{API}/reconciliation", headers=env["fin"])
    assert r.status_code == 200
    assert r.json()["current"]["chain_error"] == "chain_unavailable"


def test_bad_stale_setting_falls_back_to_default(env, chain, monkeypatch):
    import app.api.wallet_reports as reports

    real = reports.get_value

    def fake(section, key, default=None):
        if key == "reconciliation_stale_minutes":
            return "soon"
        return real(section, key, default=default)

    monkeypatch.setattr(reports, "get_value", fake)
    _set_scan(env, block=1, checked_at=datetime.now(UTC) - timedelta(minutes=5))
    r = env["client"].get(f"{API}/reconciliation", headers=env["fin"])
    assert r.status_code == 200 and r.json()["current"]["reconciliation_status"] == "current"
