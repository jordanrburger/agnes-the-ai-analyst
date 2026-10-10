from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
WALLET = "w1"


def _id() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def engine(pg_engine_with_schema):
    return pg_engine_with_schema


@pytest.fixture
def repo(engine):
    from src.repositories.wallet_finance_pg import WalletFinancePgRepository

    return WalletFinancePgRepository(engine)


@pytest.fixture
def seeded(engine):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallets (id, address, network, chain_id, asset, status, scan_cursor_block,"
                " scan_cursor_hash) VALUES (:w, '0xabc', 'base-sepolia', 84532, '0xasset', 'active', 77, '0xh77')"
            ),
            {"w": WALLET},
        )
        for uid, email, name, active, kind in (
            ("u1", "ann@example.com", "Ann", True, "human"),
            ("u2", "bob@example.com", "Bob", True, "human"),
            ("u3", "cyd@example.com", "Cyd", False, "human"),
            ("svc", "svc@example.com", "Robot", True, "service"),
        ):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, active, kind) VALUES (:i, :e, :n, :a, :k)"),
                {"i": uid, "e": email, "n": name, "a": active, "k": kind},
            )
        for aid, name in (("a1", "Scout"), ("a2", "Clerk")):
            conn.execute(
                sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:i, 'u1', :n, :i)"),
                {"i": aid, "n": name},
            )
        conn.execute(
            sa.text(
                "INSERT INTO merchants (id, origin, pay_to, network, display_name)"
                " VALUES ('m1', 'https://m1.example', '0xpay', 'base-sepolia', 'Shop One'),"
                " ('m2', 'https://m2.example', '0xpay2', 'base-sepolia', NULL)"
            )
        )
    _mandate(engine, "md1", "u1", "a1")
    _mandate(engine, "md2", "u2", "a2")
    return engine


def _mandate(
    engine, mid, user, agent, *, period="none", amount=50_000_000, status="active", created_at=None, expires_at=None
):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO spending_mandates (id, wallet_id, funding_user_id, agent_id, session_id, task,"
                " amount_atomic, period, expires_at, status, created_at)"
                " VALUES (:i, :w, :u, :a, :s, :t, :amt, :p, :exp, :st, :c)"
            ),
            {
                "i": mid,
                "w": WALLET,
                "u": user,
                "a": agent,
                "s": mid,
                "t": f"task {mid}",
                "amt": amount,
                "p": period,
                "exp": expires_at or NOW + timedelta(days=30),
                "st": status,
                "c": created_at or NOW,
            },
        )


def _purchase(
    engine,
    *,
    amount=1_000,
    state="reserved",
    reserved_at=NOW,
    user="u1",
    agent="a1",
    mandate="md1",
    merchant="m1",
    pid=None,
    signed_at=None,
):
    pid = pid or _id()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, merchant_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state, reserved_at, signed_at)"
                " VALUES (:i, :w, :md, :m, :u, :u, :a, :i, 'GET', 'https://m1.example/x', 'sha', :amt, :st, :r, :sa)"
            ),
            {
                "i": pid,
                "w": WALLET,
                "md": mandate,
                "m": merchant,
                "u": user,
                "a": agent,
                "amt": amount,
                "st": state,
                "r": reserved_at,
                "sa": signed_at,
            },
        )
    return pid


def _journal(conn, kind, amount, occurred_at, *, purchase_id=None, basis="chain", event_id=None):
    group = _id()
    counter = {"topup": "funding", "purchase": "merchant:m1", "outflow_unexplained": "unexplained"}[kind]
    for account, value in ((f"wallet:{WALLET}", amount), (counter, -amount)):
        conn.execute(
            sa.text(
                "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, purchase_id, chain_event_id,"
                " kind, occurred_at, time_basis) VALUES (:i, :g, :acc, :amt, :p, :e, :k, :o, :b)"
            ),
            {
                "i": _id(),
                "g": group,
                "acc": account,
                "amt": value,
                "p": purchase_id,
                "e": event_id,
                "k": kind,
                "o": occurred_at,
                "b": basis,
            },
        )


def _topup(engine, amount, occurred_at, *, basis="chain"):
    with engine.begin() as conn:
        _journal(conn, "topup", amount, occurred_at, basis=basis)


def _settle(engine, pid, occurred_at, *, basis="chain", block_time=None):
    with engine.begin() as conn:
        amount = conn.execute(
            sa.text("UPDATE wallet_purchases SET state = 'settled' WHERE id = :i RETURNING amount_atomic"), {"i": pid}
        ).scalar_one()
        event = _id()
        conn.execute(
            sa.text(
                "INSERT INTO wallet_chain_events (id, wallet_id, chain_id, tx_hash, log_index, block_number,"
                " block_hash, kind, purchase_id, block_time) VALUES (:i, :w, 84532, :tx, 0, 10, '0xh',"
                " 'authorization_used', :p, :bt)"
            ),
            {"i": event, "w": WALLET, "tx": "0x" + event, "p": pid, "bt": block_time or occurred_at},
        )
        _journal(conn, "purchase", -amount, occurred_at, purchase_id=pid, basis=basis, event_id=event)


def _all_pages(repo, f, *, sort, order, limit):
    seen: list[str] = []
    after = None
    while True:
        page = repo.purchase_page(f, sort=sort, order=order, after=after, limit=limit)
        seen.extend(r["id"] for r in page.rows)
        if page.next_after is None:
            return seen, page
        after = page.next_after


def test_cursor_ties_neither_duplicate_nor_skip(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    ids = {_purchase(seeded) for _ in range(25)}
    for order in ("desc", "asc"):
        seen, last = _all_pages(repo, PurchaseFilter(), sort="reserved_at", order=order, limit=7)
        assert len(seen) == 25
        assert set(seen) == ids
        assert last.total == 25
        assert last.as_of is not None


def test_amount_sort_pages(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    for amount in (5, 1, 9, 9, 3, 7):
        _purchase(seeded, amount=amount)
    seen, _ = _all_pages(repo, PurchaseFilter(), sort="amount", order="desc", limit=4)
    first = repo.purchase_page(PurchaseFilter(), sort="amount", order="desc", after=None, limit=200)
    assert [r["amount_atomic"] for r in first.rows] == [9, 9, 7, 5, 3, 1]
    assert seen == [r["id"] for r in first.rows]
    asc = repo.purchase_page(PurchaseFilter(), sort="amount", order="asc", after=None, limit=200)
    assert [r["amount_atomic"] for r in asc.rows] == [1, 3, 5, 7, 9, 9]


def test_page_limit_is_capped(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    for _ in range(3):
        _purchase(seeded)
    with pytest.raises(ValueError):
        repo.purchase_page(PurchaseFilter(), sort="reserved_at", order="desc", after=None, limit=201)
    with pytest.raises(ValueError):
        repo.purchase_page(PurchaseFilter(), sort="reserved_at", order="desc", after=None, limit=0)


def test_filters_combine(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    target = _purchase(seeded, state="settled", reserved_at=NOW - timedelta(hours=1))
    _purchase(seeded, state="reserved", reserved_at=NOW - timedelta(hours=1))
    _purchase(seeded, state="settled", reserved_at=NOW - timedelta(days=3))
    _purchase(seeded, state="settled", user="u2", agent="a2", mandate="md2", merchant="m2")
    f = PurchaseFilter(
        user_id="u1",
        agent_id="a1",
        merchant_id="m1",
        mandate_id="md1",
        states=("settled", "released"),
        since=NOW - timedelta(days=1),
        until=NOW,
    )
    page = repo.purchase_page(f, sort="reserved_at", order="desc", after=None, limit=50)
    assert [r["id"] for r in page.rows] == [target]
    assert page.total == 1
    assert page.next_after is None


def test_rows_carry_readable_identities(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    _purchase(seeded)
    row = repo.purchase_page(PurchaseFilter(), sort="reserved_at", order="desc", after=None, limit=10).rows[0]
    assert row["funding_user_email"] == "ann@example.com"
    assert row["funding_user_name"] == "Ann"
    assert row["funding_user_exists"] is True
    assert row["agent_name"] == "Scout"
    assert row["agent_exists"] is True
    assert row["merchant_origin"] == "https://m1.example"
    assert row["merchant_display_name"] == "Shop One"
    assert row["network"] == "base-sepolia"
    assert row["mandate_task"] == "task md1"


def test_deleted_user_and_agent_keep_ids(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    pid = _purchase(seeded, user="u2", agent="a2", mandate="md2")
    with seeded.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u2'"))
        conn.execute(sa.text("UPDATE agents SET deleted_at = CURRENT_TIMESTAMP WHERE id = 'a2'"))
    row = repo.purchase_page(PurchaseFilter(), sort="reserved_at", order="desc", after=None, limit=10).rows[0]
    assert row["id"] == pid
    assert row["funding_user_id"] == "u2"
    assert row["funding_user_exists"] is False
    assert row["funding_user_email"] is None
    assert row["agent_id"] == "a2"
    assert row["agent_exists"] is False
    with repo.export_purchases(PurchaseFilter(), sort="reserved_at", order="desc") as (_, rows):
        exported = list(rows)
    assert exported[0]["funding_user_id"] == "u2"
    assert exported[0]["funding_user_exists"] is False
    assert exported[0]["agent_exists"] is False


def test_renamed_user_shows_new_name(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    _purchase(seeded)
    with seeded.begin() as conn:
        conn.execute(sa.text("UPDATE users SET name = 'Annabel' WHERE id = 'u1'"))
        conn.execute(sa.text("UPDATE agents SET name = 'Scout 2' WHERE id = 'a1'"))
    row = repo.purchase_page(PurchaseFilter(), sort="reserved_at", order="desc", after=None, limit=10).rows[0]
    assert row["funding_user_id"] == "u1"
    assert row["funding_user_name"] == "Annabel"
    assert row["agent_name"] == "Scout 2"


def test_export_streams_all_rows_from_one_snapshot(repo, seeded):
    from src.repositories.wallet_finance_pg import PurchaseFilter

    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, merchant_id, funding_user_id, spent_by_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state, reserved_at)"
                " SELECT 'p' || lpad(g::text, 5, '0'), :w, 'md1', 'm1', 'u1', 'u1', 'a1', 'k' || g, 'GET', 'https://x',"
                " 'sha', g, 'signed', :r - make_interval(secs => g) FROM generate_series(1, 2500) AS g"
            ),
            {"w": WALLET, "r": NOW},
        )
    with repo.export_purchases(PurchaseFilter(), sort="reserved_at", order="desc") as (as_of, rows):
        assert as_of is not None
        first = [next(rows) for _ in range(10)]
        _settle(seeded, "p02400", NOW)
        _purchase(seeded, pid="late", reserved_at=NOW - timedelta(days=1))
        rest = list(rows)
    exported = first + rest
    assert len(exported) == 2500
    assert len({r["id"] for r in exported}) == 2500
    assert "late" not in {r["id"] for r in exported}
    assert next(r for r in exported if r["id"] == "p02400")["state"] == "signed"


def test_purchase_detail(repo, seeded):
    pid = _purchase(seeded, state="signed", amount=4_200, signed_at=NOW)
    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE wallet_purchases SET nonce = '0xn', send_attempts = 2, response_status = 204,"
                " response_body = :b, expected_deliverable = 'a report', first_sent_at = :t, last_sent_at = :t"
                " WHERE id = :i"
            ),
            {"b": b"hello", "t": NOW, "i": pid},
        )
    _settle(seeded, pid, NOW + timedelta(minutes=1))
    detail = repo.purchase_detail(pid)
    assert detail["id"] == pid
    assert detail["nonce"] == "0xn"
    assert detail["send_attempts"] == 2
    assert detail["response_bytes"] == 5
    assert detail["signed_at"] == NOW
    assert detail["first_sent_at"] == NOW
    assert detail["block_time"] == NOW + timedelta(minutes=1)
    assert detail["mandate"]["id"] == "md1"
    assert detail["mandate"]["task"] == "task md1"
    assert len(detail["chain_events"]) == 1
    assert detail["funding_user_name"] == "Ann"
    assert "response_body" not in detail
    assert repo.purchase_detail("missing") is None


def test_purchase_detail_without_body_has_null_bytes(repo, seeded):
    pid = _purchase(seeded)
    detail = repo.purchase_detail(pid)
    assert detail["response_bytes"] is None
    assert detail["block_time"] is None
    assert detail["chain_events"] == []


def test_funding_user_search_scope(repo, seeded):
    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, set_by)"
                " VALUES ('al1', 'u3', 1, 1, 'u1')"
            )
        )
    _purchase(seeded, user="u2", agent="a2", mandate="md2")
    ids = {r["id"] for r in repo.search_funding_users("", 50)}
    assert ids == {"u2", "u3"}
    assert [r["id"] for r in repo.search_funding_users("bob", 50)] == ["u2"]
    assert repo.search_funding_users("ann", 50) == []
    with seeded.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u2'"))
    gone = [r for r in repo.search_funding_users("u2", 50)]
    assert gone == [{"id": "u2", "email": None, "name": None, "exists": False}]


def test_directory_search_includes_caller_excludes_inactive_and_service(repo, seeded):
    ids = {r["id"] for r in repo.search_directory("", 50)}
    assert ids == {"u1", "u2"}
    assert [r["id"] for r in repo.search_directory("ANN", 50)] == ["u1"]
    assert repo.search_directory("cyd", 50) == []
    assert repo.search_directory("robot", 50) == []
    assert len(repo.search_directory("", 1)) == 1


def test_duckdb_backend_raises_requires_postgres(monkeypatch):
    import src.repositories as repos

    monkeypatch.setattr(repos, "use_pg", lambda: False)
    with pytest.raises(repos.RequiresPostgresBackend):
        repos.wallet_finance_repo()


D1 = datetime(2026, 9, 10, tzinfo=UTC)
D2 = D1 + timedelta(days=1)
D3 = D1 + timedelta(days=2)


def test_snapshot_without_journal_is_null(repo, seeded):
    _purchase(seeded, amount=700, state="signed")
    snap = repo.finance_snapshot(WALLET, NOW)
    assert snap.ledger_balance is None
    assert snap.available is None
    assert snap.journal_entries == 0
    assert snap.pending == 700
    assert snap.pending_count == 1
    assert snap.last_deposit is None
    assert snap.cursor_block == 77
    assert snap.scan_initialized is True
    assert snap.ledger_unknown_reason == "no_journal_entries"
    assert snap.halted_reason is None
    assert snap.scan_checked_at is None
    assert snap.as_of is not None
    assert repo.finance_snapshot("missing", NOW) is None


def test_snapshot_figures(repo, seeded):
    _topup(seeded, 10_000, NOW - timedelta(days=40))
    _topup(seeded, 5_000, NOW - timedelta(days=2))
    _purchase(seeded, amount=100, state="reserved")
    _purchase(seeded, amount=200, state="signed")
    _purchase(seeded, amount=999, state="released")
    today = _purchase(seeded, amount=300, state="signed", reserved_at=NOW - timedelta(hours=1))
    _settle(seeded, today, NOW)
    earlier = _purchase(seeded, amount=400, state="signed", reserved_at=NOW - timedelta(hours=13))
    _settle(seeded, earlier, NOW)
    old = _purchase(seeded, amount=800, state="signed", reserved_at=NOW - timedelta(days=35))
    _settle(seeded, old, NOW - timedelta(days=30))
    snap = repo.finance_snapshot(WALLET, NOW)
    assert snap.ledger_balance == 15_000 - 300 - 400 - 800
    assert snap.journal_entries == 5
    assert snap.pending == 300
    assert snap.pending_count == 2
    assert snap.signed_pending == 200
    assert snap.signed_count == 1
    assert snap.available == snap.ledger_balance - 300
    assert snap.settled_today == 300
    assert snap.settled_month == 700
    assert snap.last_deposit["amount_atomic"] == 5_000
    assert snap.last_deposit["occurred_at"] == NOW - timedelta(days=2)
    assert snap.last_deposit["time_basis"] == "chain"


def test_snapshot_consistent_under_concurrent_settlement(repo, seeded, monkeypatch):
    import src.repositories.wallet_finance_pg as module

    _topup(seeded, 10_000, NOW - timedelta(days=1))
    pid = _purchase(seeded, amount=1_000, state="signed")
    ledger_read = threading.Event()
    settled = threading.Event()
    original = module._pending_figures

    def racing(conn, wallet_id, now):
        ledger_read.set()
        assert settled.wait(10)
        return original(conn, wallet_id, now)

    monkeypatch.setattr(module, "_pending_figures", racing)
    result = {}
    worker = threading.Thread(target=lambda: result.update(snap=repo.finance_snapshot(WALLET, NOW)))
    worker.start()
    assert ledger_read.wait(10)
    _settle(seeded, pid, NOW)
    settled.set()
    worker.join(10)
    snap = result["snap"]
    assert snap.ledger_balance == 10_000
    assert snap.pending == 1_000
    assert snap.available == 9_000
    monkeypatch.setattr(module, "_pending_figures", original)
    after = repo.finance_snapshot(WALLET, NOW)
    assert after.ledger_balance == 9_000
    assert after.pending == 0
    assert after.available == 9_000


def test_period_cash_identity_holds(repo, seeded):
    _topup(seeded, 50_000, D1 - timedelta(days=5))
    _topup(seeded, 7_000, D1 + timedelta(hours=3))
    p = _purchase(seeded, amount=1_500, state="signed", reserved_at=D1)
    _settle(seeded, p, D1 + timedelta(hours=5))
    with seeded.begin() as conn:
        _journal(conn, "outflow_unexplained", -2_000, D2)
    _topup(seeded, 1, D3 + timedelta(days=1))
    cash = repo.period_cash(WALLET, D1, D3)
    assert cash.opening == 50_000
    assert cash.deposits == 7_000
    assert cash.deposit_count == 1
    assert cash.settled_outflows == 1_500
    assert cash.settled_count == 1
    assert cash.unexplained_outflows == 2_000
    assert cash.unexplained_count == 1
    assert cash.adjustments == 0
    assert cash.closing == 50_000 + 7_000 - 1_500 - 2_000
    assert (
        cash.opening + cash.deposits - cash.settled_outflows - cash.unexplained_outflows + cash.adjustments
        == cash.closing
    )
    assert cash.as_of is not None


def test_period_cash_without_earlier_journal_has_null_opening(repo, seeded):
    _topup(seeded, 7_000, D2)
    first = repo.period_cash(WALLET, D1, D2)
    assert first.opening is None
    assert first.closing is None
    second = repo.period_cash(WALLET, D2, D3)
    assert second.opening is None
    assert second.closing == 7_000


def test_period_cash_is_dated_by_chain_not_recording(repo, seeded):
    _topup(seeded, 3_000, D1 + timedelta(hours=23))
    with seeded.begin() as conn:
        conn.execute(sa.text("UPDATE wallet_journal SET recorded_at = :r"), {"r": D3 + timedelta(hours=1)})
    assert repo.period_cash(WALLET, D1, D2).deposits == 3_000
    assert repo.period_cash(WALLET, D3, D3 + timedelta(days=1)).deposits == 0


def test_period_cash_discloses_recorded_basis_entries(repo, seeded):
    _topup(seeded, 3_000, D1 + timedelta(hours=1), basis="recorded")
    _topup(seeded, 4_000, D1 + timedelta(hours=2))
    _topup(seeded, 5_000, D2 + timedelta(hours=2), basis="recorded")
    cash = repo.period_cash(WALLET, D1, D2)
    assert cash.recorded_basis_entries == 1
    assert cash.deposits == 7_000


def test_historical_period_has_no_current_pending(repo, seeded):
    _topup(seeded, 9_000, D1)
    _purchase(seeded, amount=500, state="signed", reserved_at=D1 + timedelta(hours=1))
    _purchase(seeded, amount=700, state="reserved", reserved_at=NOW)
    cash = repo.period_cash(WALLET, D1, D2)
    assert not hasattr(cash, "pending")
    assert not hasattr(cash, "available")
    assert cash.closing == 9_000
    assert cash.settled_outflows == 0
    assert cash.bridge["reserved_in_still_pending"] == 500


def test_bridge_counts_cross_midnight_purchase_once(repo, seeded):
    _topup(seeded, 9_000, D1 - timedelta(days=1))
    p = _purchase(seeded, amount=250, state="signed", reserved_at=D2 - timedelta(minutes=1))
    _settle(seeded, p, D2 + timedelta(minutes=1))
    day1 = repo.period_cash(WALLET, D1, D2).bridge
    day2 = repo.period_cash(WALLET, D2, D3).bridge
    both = repo.period_cash(WALLET, D1, D3).bridge
    assert day1 == {
        "reserved_in_period_settled": 0,
        "settled_in_period": 0,
        "reserved_before_settled_in": 0,
        "reserved_in_settled_after": 250,
        "reserved_in_still_pending": 0,
    }
    assert day2 == {
        "reserved_in_period_settled": 0,
        "settled_in_period": 250,
        "reserved_before_settled_in": 250,
        "reserved_in_settled_after": 0,
        "reserved_in_still_pending": 0,
    }
    assert both == {
        "reserved_in_period_settled": 250,
        "settled_in_period": 250,
        "reserved_before_settled_in": 0,
        "reserved_in_settled_after": 0,
        "reserved_in_still_pending": 0,
    }
    assert repo.period_cash(WALLET, D2, D3).settled_outflows == 250
    assert repo.period_cash(WALLET, D1, D2).settled_outflows == 0


def test_exposure_per_scope_reserved_and_signed(repo, seeded):
    _purchase(seeded, amount=100, state="reserved")
    _purchase(seeded, amount=200, state="signed")
    _purchase(seeded, amount=400, state="signed", user="u2", agent="a2", mandate="md2", merchant="m2")
    _purchase(seeded, amount=999, state="released")
    wallet_exposure = repo.exposure("wallet", WALLET)
    assert wallet_exposure.pop("as_of") is not None
    assert wallet_exposure == {"reserved": 100, "signed": 600, "count": 3}
    assert _without_as_of(repo.exposure("user", "u1")) == {"reserved": 100, "signed": 200, "count": 2}
    assert _without_as_of(repo.exposure("mandate", "md2")) == {"reserved": 0, "signed": 400, "count": 1}
    assert _without_as_of(repo.exposure("merchant", "m1")) == {"reserved": 100, "signed": 200, "count": 2}
    assert _without_as_of(repo.exposure("merchant", "none")) == {"reserved": 0, "signed": 0, "count": 0}
    with pytest.raises(ValueError):
        repo.exposure("agent", "a1")


def _without_as_of(result):
    return {k: v for k, v in result.items() if k != "as_of"}


def test_ledger_page_keyset_and_kind_filter(repo, seeded):
    for hour in range(5):
        _topup(seeded, 100 + hour, D1 + timedelta(hours=hour))
    with seeded.begin() as conn:
        _journal(conn, "outflow_unexplained", -50, D1 + timedelta(hours=2))
    seen = []
    after = None
    while True:
        page = repo.ledger_page(WALLET, since=D1, until=D2, kind=None, after=after, limit=2)
        seen.extend(page.rows)
        if page.next_after is None:
            break
        after = page.next_after
    assert len(seen) == 6
    assert len({r["id"] for r in seen}) == 6
    assert page.total == 6
    assert [r["occurred_at"] for r in seen] == sorted((r["occurred_at"] for r in seen), reverse=True)
    only = repo.ledger_page(WALLET, since=None, until=None, kind="outflow_unexplained", after=None, limit=10)
    assert [r["amount_atomic"] for r in only.rows] == [-50]
    assert only.rows[0]["time_basis"] == "chain"
    assert "recorded_at" in only.rows[0]
    with repo.export_ledger(WALLET, since=D1, until=D2, kind="topup") as (as_of, rows):
        exported = list(rows)
    assert as_of is not None
    assert len(exported) == 5


OCT = datetime(2026, 10, 1, tzinfo=UTC)
NOV = datetime(2026, 11, 1, tzinfo=UTC)


def _mandate_rows(repo, f, limit=50):
    return {r["id"]: r for r in repo.mandate_page(f, now=NOW, after=None, limit=limit).rows}


def test_monthly_mandate_usage_resets_at_month_boundary(repo, seeded):
    from src.repositories.wallet_finance_pg import MandateFilter

    _mandate(seeded, "md3", "u1", "a2", period="monthly", amount=10_000)
    last_month = _purchase(seeded, amount=500, state="signed", mandate="md3", reserved_at=OCT - timedelta(seconds=1))
    _settle(seeded, last_month, OCT + timedelta(minutes=5))
    _purchase(seeded, amount=300, state="signed", mandate="md3", reserved_at=OCT - timedelta(minutes=1))
    this_month = _purchase(seeded, amount=200, state="signed", mandate="md3", reserved_at=OCT)
    _settle(seeded, this_month, OCT + timedelta(minutes=1))
    _purchase(seeded, amount=100, state="reserved", mandate="md3", reserved_at=NOW)
    row = _mandate_rows(repo, MandateFilter(mandate_id="md3"))["md3"]
    assert row["settled_atomic"] == 200
    assert row["pending_atomic"] == 400
    assert row["remaining_atomic"] == 10_000 - 600
    assert row["usage_window_start"] == OCT
    assert row["usage_window_end"] == NOV
    assert row["funding_user_name"] == "Ann"
    assert row["agent_name"] == "Clerk"


def test_lifetime_mandate_usage(repo, seeded):
    from src.repositories.wallet_finance_pg import MandateFilter

    old = _purchase(seeded, amount=500, state="signed", reserved_at=OCT - timedelta(days=40))
    _settle(seeded, old, OCT - timedelta(days=39))
    _purchase(seeded, amount=70, state="signed", reserved_at=OCT - timedelta(days=3))
    _purchase(seeded, amount=999, state="released", reserved_at=NOW)
    row = _mandate_rows(repo, MandateFilter(mandate_id="md1"))["md1"]
    assert row["settled_atomic"] == 500
    assert row["pending_atomic"] == 70
    assert row["usage_window_start"] is None
    assert row["usage_window_end"] is None


def test_expired_and_revoked_mandates_listed_with_usage(repo, seeded):
    from src.repositories.wallet_finance_pg import MandateFilter

    _mandate(seeded, "md_rev", "u1", "a2", status="revoked")
    _mandate(seeded, "md_old", "u2", "a1", expires_at=NOW - timedelta(days=1))
    paid = _purchase(seeded, amount=40, state="signed", mandate="md_rev")
    _settle(seeded, paid, NOW)
    _purchase(seeded, amount=60, state="signed", mandate="md_old", user="u2")
    every = _mandate_rows(repo, MandateFilter())
    assert set(every) == {"md1", "md2", "md_rev", "md_old"}
    assert every["md_rev"]["effective_status"] == "revoked"
    assert every["md_rev"]["settled_atomic"] == 40
    assert every["md_old"]["status"] == "active"
    assert every["md_old"]["effective_status"] == "expired"
    assert every["md_old"]["pending_atomic"] == 60
    assert every["md_rev"]["remaining_atomic"] is None
    assert every["md_old"]["remaining_atomic"] is None
    assert every["md1"]["remaining_atomic"] == 50_000_000
    assert set(_mandate_rows(repo, MandateFilter(status="expired"))) == {"md_old"}
    assert set(_mandate_rows(repo, MandateFilter(status="active"))) == {"md1", "md2"}
    assert set(_mandate_rows(repo, MandateFilter(user_id="u2"))) == {"md2", "md_old"}
    assert set(_mandate_rows(repo, MandateFilter(agent_id="a2", status="revoked"))) == {"md_rev"}


def test_mandate_page_keyset(repo, seeded):
    from src.repositories.wallet_finance_pg import MandateFilter

    for n in range(5):
        _mandate(seeded, f"mx{n}", "u1", "a1", status="revoked", created_at=NOW)
    seen = []
    after = None
    while True:
        page = repo.mandate_page(MandateFilter(), now=NOW, after=after, limit=2)
        seen.extend(r["id"] for r in page.rows)
        if page.next_after is None:
            break
        after = page.next_after
    assert len(seen) == 7
    assert len(set(seen)) == 7
    assert page.total == 7


def test_mandate_limits_list_allowance_merchants_and_wallet(repo, seeded):
    _mandate(seeded, "md3", "u1", "a2", period="monthly", amount=10_000)
    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, set_by)"
                " VALUES ('al1', 'u1', 1000, 20000, 'u2')"
            )
        )
        conn.execute(
            sa.text(
                "UPDATE merchants SET status = 'promoted', daily_atomic = 400, monthly_atomic = NULL WHERE id = 'm1'"
            )
        )
    _topup(seeded, 5_000, NOW - timedelta(days=1))
    _purchase(seeded, amount=150, state="signed", mandate="md3")
    limits = repo.mandate_limits("md3", NOW)
    assert limits["mandate"]["usage_window_start"] == OCT
    assert limits["mandate"]["pending_atomic"] == 150
    assert limits["mandate"]["remaining_atomic"] == 10_000 - 150
    assert limits["allowance"]["daily_atomic"] == 1000
    assert limits["allowance"]["today_pending"] == 150
    assert limits["allowance"]["daily_remaining"] == 850
    assert limits["allowance"]["monthly_remaining"] == 20_000 - 150
    merchants = {m["merchant_id"]: m for m in limits["merchant_limits"]}
    assert set(merchants) == {"m1"}
    assert merchants["m1"]["daily_atomic"] == 400
    assert merchants["m1"]["today_used"] == 150
    assert limits["wallet"]["ledger_balance"] == 5_000
    assert limits["wallet"]["pending"] == 150
    assert limits["wallet"]["available"] == 4_850
    assert limits["wallet"]["status"] == "active"
    assert limits["as_of"] is not None
    assert repo.mandate_limits("missing", NOW) is None


def test_mandate_limits_without_allowance_or_ledger(repo, seeded):
    limits = repo.mandate_limits("md2", NOW)
    assert limits["allowance"] is None
    assert limits["wallet"]["available"] is None
    assert limits["merchant_limits"] == []


def test_allowance_usage_reservation_basis(repo, seeded):
    yesterday = _purchase(seeded, amount=400, state="signed", reserved_at=NOW - timedelta(days=1))
    _settle(seeded, yesterday, NOW)
    _purchase(seeded, amount=50, state="reserved", reserved_at=NOW - timedelta(hours=1))
    today = _purchase(seeded, amount=20, state="signed", reserved_at=NOW - timedelta(hours=2))
    _settle(seeded, today, NOW)
    _purchase(seeded, amount=9, state="signed", reserved_at=OCT - timedelta(minutes=1))
    _purchase(seeded, amount=7, state="signed", reserved_at=NOW, user="u2", agent="a2", mandate="md2")
    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, set_by)"
                " VALUES ('al3', 'u3', 1, 1, 'u1')"
            )
        )
    usage = repo.allowance_usage(NOW)
    assert usage["u1"] == {"today_settled": 20, "today_pending": 59, "month_settled": 420, "month_pending": 59}
    assert usage["u2"] == {"today_settled": 0, "today_pending": 7, "month_settled": 0, "month_pending": 7}
    assert usage["u3"] == {"today_settled": 0, "today_pending": 0, "month_settled": 0, "month_pending": 0}


def test_overdue_signed_threshold(repo, seeded):
    cutoff = NOW - timedelta(minutes=15)
    _purchase(seeded, amount=10, state="signed", signed_at=NOW - timedelta(minutes=20))
    _purchase(seeded, amount=30, state="signed", signed_at=NOW - timedelta(hours=2))
    _purchase(seeded, amount=99, state="signed", signed_at=NOW - timedelta(minutes=5))
    _purchase(seeded, amount=5, state="signed", reserved_at=NOW - timedelta(hours=3))
    _purchase(seeded, amount=77, state="reserved", reserved_at=NOW - timedelta(hours=3))
    overdue = repo.overdue_signed(WALLET, cutoff)
    assert overdue == {"count": 3, "amount": 45, "oldest_at": NOW - timedelta(hours=3)}
    assert repo.overdue_signed(WALLET, NOW - timedelta(days=1)) == {"count": 0, "amount": 0, "oldest_at": None}


def test_unexplained_since(repo, seeded):
    with seeded.begin() as conn:
        _journal(conn, "outflow_unexplained", -100, NOW - timedelta(days=10))
        _journal(conn, "outflow_unexplained", -200, NOW - timedelta(days=2))
        _journal(conn, "outflow_unexplained", -300, NOW - timedelta(hours=1))
    _topup(seeded, 1_000, NOW)
    assert repo.unexplained_since(WALLET, NOW - timedelta(days=7)) == {
        "count": 2,
        "amount": 500,
        "latest_at": NOW - timedelta(hours=1),
    }
    assert repo.unexplained_since(WALLET, NOW) == {"count": 0, "amount": 0, "latest_at": None}


def test_merchant_counts(repo, seeded):
    for state in ("reserved", "signed", "released", "refused", "signed"):
        _purchase(seeded, state=state)
    settled = _purchase(seeded, state="signed", merchant="m2", user="u2", agent="a2", mandate="md2")
    _settle(seeded, settled, NOW)
    _purchase(seeded, state="refused", merchant=None)
    counts = repo.merchant_counts()
    assert counts == {
        "m1": {"total": 5, "settled": 0, "pending": 3, "released": 1, "refused": 1},
        "m2": {"total": 1, "settled": 1, "pending": 0, "released": 0, "refused": 0},
    }


def test_snapshot_uninitialized_scan_has_null_cursor(repo, seeded):
    with seeded.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_cursor_hash = NULL, scan_cursor_block = 0"))
    _topup(seeded, 100, NOW)
    snap = repo.finance_snapshot(WALLET, NOW)
    assert snap.cursor_block is None
    assert snap.scan_initialized is False
    assert snap.ledger_unknown_reason is None
    assert snap.ledger_balance == 100


def test_revoked_by_resolves_identity_and_keeps_id(repo, seeded):
    from src.repositories.wallet_finance_pg import MandateFilter

    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE spending_mandates SET status = 'revoked', revoked_by = 'u2', revoked_at = :t WHERE id = 'md1'"
            ),
            {"t": NOW},
        )
    row = _mandate_rows(repo, MandateFilter(mandate_id="md1"))["md1"]
    assert row["revoked_by"] == "u2"
    assert row["revoked_by_name"] == "Bob"
    assert row["revoked_by_email"] == "bob@example.com"
    assert row["revoked_by_exists"] is True
    with seeded.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u2'"))
    row = _mandate_rows(repo, MandateFilter(mandate_id="md1"))["md1"]
    assert row["revoked_by"] == "u2"
    assert row["revoked_by_exists"] is False
    assert row["revoked_by_name"] is None
    active = _mandate_rows(repo, MandateFilter(mandate_id="md2"))["md2"]
    assert active["revoked_by"] is None
    assert active["revoked_by_exists"] is False


def test_unknown_filter_values_raise_typed_error(repo, seeded):
    from src.repositories.wallet_finance_pg import InvalidFinanceQuery, MandateFilter, PurchaseFilter

    with pytest.raises(InvalidFinanceQuery):
        repo.purchase_page(PurchaseFilter(states=("bogus",)), sort="reserved_at", order="desc", after=None, limit=5)
    with pytest.raises(InvalidFinanceQuery):
        repo.purchase_page(PurchaseFilter(), sort="price", order="desc", after=None, limit=5)
    with pytest.raises(InvalidFinanceQuery):
        repo.purchase_page(PurchaseFilter(), sort="amount", order="up", after=None, limit=5)
    with pytest.raises(InvalidFinanceQuery):
        repo.ledger_page(WALLET, since=None, until=None, kind="refund", after=None, limit=5)
    with pytest.raises(InvalidFinanceQuery):
        repo.mandate_page(MandateFilter(status="paused"), now=NOW, after=None, limit=5)
    with pytest.raises(InvalidFinanceQuery):
        repo.exposure("agent", "a1")
    with pytest.raises(InvalidFinanceQuery):
        repo.purchase_page(PurchaseFilter(), sort="amount", order="desc", after=None, limit=500)


@pytest.mark.parametrize(
    ("sort", "after"),
    [
        ("reserved_at", ("2026-10-02", "x")),
        ("reserved_at", (NOW.replace(tzinfo=None), "x")),
        ("reserved_at", (NOW, 5)),
        ("amount", ("10", "x")),
        ("amount", (True, "x")),
        ("amount", (10,)),
        ("amount", "notatuple"),
    ],
)
def test_cursor_positions_are_type_checked(repo, seeded, sort, after):
    from src.repositories.wallet_finance_pg import InvalidFinanceQuery, PurchaseFilter

    with pytest.raises(InvalidFinanceQuery):
        repo.purchase_page(PurchaseFilter(), sort=sort, order="desc", after=after, limit=5)


def test_cursor_positions_type_checked_for_ledger_and_mandates(repo, seeded):
    from src.repositories.wallet_finance_pg import InvalidFinanceQuery, MandateFilter, PurchaseFilter

    with pytest.raises(InvalidFinanceQuery):
        repo.ledger_page(WALLET, since=None, until=None, kind=None, after=(7, "x"), limit=5)
    with pytest.raises(InvalidFinanceQuery):
        repo.mandate_page(MandateFilter(), now=NOW, after=("yesterday", "x"), limit=5)
    page = repo.purchase_page(PurchaseFilter(), sort="amount", order="desc", after=(10, "x"), limit=5)
    assert page.rows == []


def test_naive_datetimes_are_refused(repo, seeded):
    from src.repositories.wallet_finance_pg import InvalidFinanceQuery, MandateFilter, PurchaseFilter

    naive = NOW.replace(tzinfo=None)
    calls = [
        lambda: repo.purchase_page(PurchaseFilter(since=naive), sort="amount", order="desc", after=None, limit=5),
        lambda: repo.export_purchases(PurchaseFilter(until=naive), sort="amount", order="desc").__enter__(),
        lambda: repo.period_cash(WALLET, naive, NOW),
        lambda: repo.period_cash(WALLET, NOW, naive),
        lambda: repo.ledger_page(WALLET, since=naive, until=None, kind=None, after=None, limit=5),
        lambda: repo.export_ledger(WALLET, since=None, until=naive, kind=None).__enter__(),
        lambda: repo.overdue_signed(WALLET, naive),
        lambda: repo.unexplained_since(WALLET, naive),
        lambda: repo.finance_snapshot(WALLET, naive),
        lambda: repo.mandate_page(MandateFilter(), now=naive, after=None, limit=5),
        lambda: repo.mandate_limits("md1", naive),
        lambda: repo.allowance_usage(naive),
    ]
    for call in calls:
        with pytest.raises(InvalidFinanceQuery):
            call()


def test_mandate_limits_frozen_allowance_and_blocks(repo, seeded):
    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, frozen, set_by)"
                " VALUES ('al1', 'u1', 1000, 20000, TRUE, 'u2')"
            )
        )
        conn.execute(sa.text("UPDATE wallets SET status = 'frozen'"))
        conn.execute(sa.text("UPDATE spending_mandates SET status = 'revoked' WHERE id = 'md1'"))
    limits = repo.mandate_limits("md1", NOW, max_purchase_atomic=5_000_000)
    assert limits["allowance"]["daily_remaining"] == 0
    assert limits["allowance"]["monthly_remaining"] == 0
    assert limits["instance_ceiling_atomic"] == 5_000_000
    assert set(limits["blocks"]) == {"user_frozen", "wallet_not_active", "mandate_not_active"}
    clear = repo.mandate_limits("md2", NOW)
    assert clear["blocks"] == ["no_allowance", "wallet_not_active"]
    assert clear["instance_ceiling_atomic"] is None


def _reimport(engine, new_id: str, *, address: str = "0xABC", network: str = "base-sepolia") -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET status = 'retired' WHERE status <> 'retired'"))
        conn.execute(
            sa.text(
                "INSERT INTO wallets (id, address, network, chain_id, asset, status, scan_cursor_block,"
                " scan_cursor_hash) VALUES (:w, :a, :n, 84532, '0xasset', 'active', 77, '0xh77')"
            ),
            {"w": new_id, "a": address, "n": network},
        )


def _settled_on(engine, wallet_id: str, amount: int, at: datetime) -> str:
    pid = _purchase(engine, amount=amount, state="signed", reserved_at=at)
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET wallet_id = :w, state = 'settled' WHERE id = :i"),
            {"w": wallet_id, "i": pid},
        )
        for account, value in ((f"wallet:{wallet_id}", -amount), ("merchant:m1", amount)):
            conn.execute(
                sa.text(
                    "INSERT INTO wallet_journal (id, entry_group, account, amount_atomic, purchase_id, kind,"
                    " occurred_at, time_basis) VALUES (:i, :g, :acc, :amt, :p, 'purchase', :o, 'chain')"
                ),
                {"i": _id(), "g": pid, "acc": account, "amt": value, "p": pid, "o": at},
            )
    return pid


def test_reimported_wallet_carries_every_generation(repo, seeded):
    _topup(seeded, 100_000_000, NOW - timedelta(days=3))
    _reimport(seeded, "w2")
    _settled_on(seeded, "w2", 2_000_000, NOW - timedelta(hours=1))
    with seeded.begin() as conn:
        conn.execute(
            sa.text("UPDATE wallet_purchases SET wallet_id = 'w2' WHERE id = :i"), {"i": _purchase(seeded, amount=500)}
        )
    snap = repo.finance_snapshot("w2", NOW)
    assert snap.ledger_balance == 98_000_000
    assert snap.pending == 500
    assert snap.available == 98_000_000 - 500
    assert snap.settled_today == 2_000_000
    assert snap.last_deposit["amount_atomic"] == 100_000_000
    period = repo.period_cash("w2", NOW - timedelta(days=1), NOW + timedelta(days=1))
    assert period.opening == 100_000_000
    assert period.settled_outflows == 2_000_000
    assert period.closing == 98_000_000
    assert period.bridge["settled_in_period"] == 2_000_000
    page = repo.ledger_page("w2", since=None, until=None, kind=None, after=None, limit=10)
    assert page.total == 2
    assert sorted(r["kind"] for r in page.rows) == ["purchase", "topup"]
    assert repo.exposure("wallet", "w2")["reserved"] == 500
    _reimport(seeded, "w3", network="base")
    assert repo.finance_snapshot("w3", NOW).ledger_balance is None


def test_snapshot_carries_the_highest_scan_cursor_of_every_generation(repo, seeded):
    assert repo.finance_snapshot(WALLET, NOW).generations_cursor_block == 77
    with seeded.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_cursor_block = 90 WHERE id = :w"), {"w": WALLET})
    _reimport(seeded, "w2")
    assert repo.finance_snapshot("w2", NOW).generations_cursor_block == 90
    _reimport(seeded, "w3", address="0xdef")
    assert repo.finance_snapshot("w3", NOW).generations_cursor_block == 77
    with seeded.begin() as conn:
        conn.execute(sa.text("UPDATE wallets SET scan_cursor_hash = NULL WHERE id = 'w3'"))
    assert repo.finance_snapshot("w3", NOW).generations_cursor_block is None


def test_headroom_counts_exposure_reserved_before_the_window(repo, seeded):
    _mandate(seeded, "md3", "u1", "a2", period="monthly", amount=10_000)
    with seeded.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallet_allowances (id, user_id, daily_atomic, monthly_atomic, set_by)"
                " VALUES ('al1', 'u1', 1000, 20000, 'u2')"
            )
        )
    _purchase(seeded, amount=250, state="signed", mandate="md3", reserved_at=OCT - timedelta(days=2))
    limits = repo.mandate_limits("md3", NOW)
    assert limits["mandate"]["pending_atomic"] == 250
    assert limits["mandate"]["remaining_atomic"] == 10_000 - 250
    assert limits["allowance"]["today_pending"] == 250
    assert limits["allowance"]["daily_remaining"] == 750
    assert limits["allowance"]["monthly_remaining"] == 20_000 - 250
