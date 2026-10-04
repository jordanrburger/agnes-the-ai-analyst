from __future__ import annotations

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
                "INSERT INTO wallets (id, address, network, chain_id, asset, status, scan_cursor_block)"
                " VALUES (:w, '0xabc', 'base-sepolia', 84532, '0xasset', 'active', 77)"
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


def _mandate(engine, mid, user, agent, *, period="none", amount=50_000_000, status="active", created_at=None):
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
                "exp": NOW + timedelta(days=30),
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
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, merchant_id, funding_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state, reserved_at, signed_at)"
                " VALUES (:i, :w, :md, :m, :u, :a, :i, 'GET', 'https://m1.example/x', 'sha', :amt, :st, :r, :sa)"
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
                "INSERT INTO wallet_purchases (id, wallet_id, mandate_id, merchant_id, funding_user_id, agent_id,"
                " idempotency_key, method, url, request_sha256, amount_atomic, state, reserved_at)"
                " SELECT 'p' || lpad(g::text, 5, '0'), :w, 'md1', 'm1', 'u1', 'a1', 'k' || g, 'GET', 'https://x',"
                " 'sha', g, 'signed', :r - make_interval(secs => g) FROM generate_series(1, 2500) AS g"
            ),
            {"w": WALLET, "r": NOW},
        )
    with repo.export_purchases(PurchaseFilter(), sort="reserved_at", order="desc") as (as_of, rows):
        assert as_of is not None
        first = [next(rows) for _ in range(10)]
        _settle(seeded, "p02400", NOW)
        _purchase(seeded, pid="late", reserved_at=NOW + timedelta(hours=1))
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
