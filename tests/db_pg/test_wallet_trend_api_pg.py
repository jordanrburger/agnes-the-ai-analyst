from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import sqlalchemy as sa

from tests.db_pg.test_wallet_reports_api_pg import (
    ADDR,
    API,
    USD,
    _post,
    _reserve,
    _set_scan,
    _settle,
    _sign,
    chain,
    env,
)

__all__ = ["chain", "env"]

JAN = datetime(2026, 1, 1, tzinfo=UTC)
WEEK = {"since": "2026-01-01", "until": "2026-01-08"}


def _attribute(env, purchase, *, user=None, agent=None, merchant=None):
    sets = {"funding_user_id": user, "agent_id": agent, "merchant_id": merchant}
    changes = {k: v for k, v in sets.items() if v is not None}
    clause = ", ".join(f"{k} = :{k}" for k in changes)
    with env["repo"]._engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE wallet_purchases SET {clause} WHERE id = :i"), {**changes, "i": purchase["id"]})


def _agent(env, agent_id, name):
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:i, 'owner1', :n, :i)"),
            {"i": agent_id, "n": name},
        )


def _trend(env, headers=None, **params):
    return env["client"].get(f"{API}/trend", headers=headers or env["reader"], params=params)


def _top(env, headers=None, **params):
    return env["client"].get(f"{API}/top", headers=headers or env["reader"], params=params)


def test_trend_fills_empty_days_with_zero_spend(env, chain):
    purchase = _reserve(env, amount=10 * USD, reserved_at=JAN + timedelta(days=2, hours=9))
    _settle(env, purchase, JAN + timedelta(days=2, hours=10))
    r = _trend(env, **WEEK, basis="reservation")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["basis"] == "reservation" and body["timezone"] == "UTC" and body["as_of"]
    assert body["since"] == "2026-01-01" and body["until"] == "2026-01-08"
    assert [d["day"] for d in body["days"]] == [str(date(2026, 1, 1) + timedelta(days=i)) for i in range(7)]
    assert [d["settled_usd"] for d in body["days"]] == ["0", "0", "10", "0", "0", "0", "0"]
    assert all(d["pending_usd"] == "0" for d in body["days"])
    assert body["total_usd"] == "10"


def test_trend_basis_differs_across_midnight(env, chain):
    purchase = _reserve(env, amount=4 * USD, reserved_at=JAN + timedelta(days=2, hours=23, minutes=50))
    _settle(env, purchase, JAN + timedelta(days=3, minutes=10))
    pending = _reserve(env, amount=1 * USD, reserved_at=JAN + timedelta(days=4))
    _sign(env, pending)
    reservation = _trend(env, **WEEK, basis="reservation").json()["days"]
    cash = _trend(env, **WEEK, basis="chain").json()
    assert reservation[2]["settled_usd"] == "4" and reservation[3]["settled_usd"] == "0"
    assert reservation[4]["pending_usd"] == "1"
    assert cash["days"][2]["settled_usd"] == "0" and cash["days"][3]["settled_usd"] == "4"
    assert all(d["pending_usd"] is None for d in cash["days"])
    assert cash["recorded_basis_entries"] == 0


def test_change_pct_null_without_previous(env, chain):
    purchase = _reserve(env, amount=10 * USD, reserved_at=JAN + timedelta(days=1))
    _settle(env, purchase, JAN + timedelta(days=1))
    body = _trend(env, **WEEK, basis="reservation").json()
    assert body["previous_since"] == "2025-12-25" and body["previous_until"] == "2026-01-01"
    assert body["previous_total_usd"] == "0" and body["change_pct"] is None
    earlier = _reserve(env, amount=4 * USD, reserved_at=JAN - timedelta(days=3))
    _settle(env, earlier, JAN - timedelta(days=3))
    body = _trend(env, **WEEK, basis="reservation").json()
    assert body["previous_total_usd"] == "4" and body["change_pct"] == "150.0"


def test_trend_recorded_basis_split_by_period(env, chain):
    for when in (JAN - timedelta(days=2), JAN + timedelta(days=2)):
        purchase = _reserve(env, amount=2 * USD, reserved_at=when)
        _sign(env, purchase)
        _post(env, "purchase", -purchase["amount_atomic"], when, purchase_id=purchase["id"], basis="recorded")
    cash = _trend(env, **WEEK, basis="chain").json()
    assert cash["recorded_basis_entries"] == 1 and cash["previous_recorded_basis_entries"] == 1
    reservation = _trend(env, **WEEK, basis="reservation").json()
    assert reservation["recorded_basis_entries"] is None
    assert reservation["previous_recorded_basis_entries"] is None


def test_trend_states_whether_current_period_is_complete(env, chain):
    assert _trend(env, **WEEK).json()["current_period_complete"] is True
    assert _trend(env).json()["current_period_complete"] is False


def test_chain_trend_carries_reconciliation_lag(env, chain):
    checked = datetime(2026, 1, 5, 12, tzinfo=UTC)
    _set_scan(env, block=77, checked_at=checked)
    cash = _trend(env, **WEEK, basis="chain").json()
    assert cash["reconciled_through_block"] == 77
    assert datetime.fromisoformat(cash["scan_checked_at"]) == checked
    reservation = _trend(env, **WEEK, basis="reservation").json()
    assert reservation["reconciled_through_block"] is None and reservation["scan_checked_at"] is None


def test_trend_defaults_and_bounds(env, chain):
    body = _trend(env).json()
    assert body["basis"] == "reservation" and len(body["days"]) == 30
    assert body["until"] == str(datetime.now(UTC).date() + timedelta(days=1))
    for params, code in (
        ({"since": "2026-01-08", "until": "2026-01-01"}, "invalid_period"),
        ({"since": "2024-01-01", "until": "2026-01-01"}, "period_too_long"),
    ):
        r = _trend(env, **params)
        assert r.status_code == 422 and r.json()["detail"]["code"] == code
    assert _trend(env, basis="recorded").status_code == 422


def test_trend_counts_wallet_generations(env, chain):
    old = _reserve(env, amount=3 * USD, reserved_at=JAN + timedelta(days=1))
    _settle(env, old, JAN + timedelta(days=1))
    env["repo"].retire_live_wallet()
    with env["repo"]._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO wallets (id, address, network, chain_id, asset, status) VALUES"
                " ('gen2', :a, 'base-sepolia', 84532, '0xasset', 'active')"
            ),
            {"a": ADDR.upper().replace("0X", "0x")},
        )
    for basis in ("reservation", "chain"):
        assert _trend(env, **WEEK, basis=basis).json()["total_usd"] == "3", basis


def test_top_by_each_dimension(env, chain):
    env["repo"].upsert_merchant("https://n.example", "0x" + "ef" * 20, "base-sepolia", "a1")
    other = next(m for m in env["repo"].list_merchants() if m["origin"] == "https://n.example")
    _agent(env, "a2", "Scout")
    big = _reserve(env, amount=9 * USD, reserved_at=JAN + timedelta(days=1))
    _attribute(env, big, user="fin1", agent="a2", merchant=other["id"])
    _settle(env, big, JAN + timedelta(days=1))
    small = _reserve(env, amount=2 * USD, reserved_at=JAN + timedelta(days=2))
    _settle(env, small, JAN + timedelta(days=2))
    waiting = _reserve(env, amount=1 * USD, reserved_at=JAN + timedelta(days=3))
    _sign(env, waiting)
    expected = {
        "merchant": [(other["id"], "9", "0", 1), (env["merchant"]["id"], "2", "1", 2)],
        "person": [("fin1", "9", "0", 1), ("owner1", "2", "1", 2)],
        "agent": [("a2", "9", "0", 1), ("a1", "2", "1", 2)],
    }
    for dimension, rows in expected.items():
        r = _top(env, dimension=dimension, **WEEK)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["dimension"] == dimension and body["basis"] == "reservation" and body["as_of"]
        assert body["timezone"] == "UTC" and body["order_by"] == ["settled_desc", "pending_desc", "id_asc"]
        got = [
            (row[dimension]["id"], row["settled_usd"], row["pending_usd"], row["purchase_count"])
            for row in body["rows"]
        ]
        assert got == rows, dimension
    people = _top(env, dimension="person", **WEEK).json()["rows"]
    assert people[0]["person"] == {"id": "fin1", "name": "Fin", "email": "fin@test.com", "deleted": False}
    agents = _top(env, dimension="agent", **WEEK).json()["rows"]
    assert agents[0]["agent"] == {"id": "a2", "name": "Scout", "deleted": False}
    merchants = _top(env, dimension="merchant", **WEEK).json()["rows"]
    assert merchants[0]["merchant"]["origin"] == "https://n.example"
    assert len(_top(env, dimension="merchant", limit=1, **WEEK).json()["rows"]) == 1
    assert _top(env, dimension="merchant", limit=21).status_code == 422
    assert _top(env, dimension="wallet").status_code == 422


def test_top_keeps_deleted_refs(env, chain):
    purchase = _reserve(env, amount=5 * USD, reserved_at=JAN + timedelta(days=1))
    _attribute(env, purchase, user="ghost")
    _settle(env, purchase, JAN + timedelta(days=1))
    person = _top(env, dimension="person", **WEEK).json()["rows"][0]["person"]
    assert person == {"id": "ghost", "name": None, "email": None, "deleted": True}
    agent = _top(env, dimension="agent", **WEEK).json()["rows"][0]["agent"]
    assert agent == {"id": "a1", "name": None, "deleted": True}


def test_largest_purchases_explicit_order(env, chain):
    made = []
    for amount, day in ((5, 1), (5, 2), (8, 3)):
        purchase = _reserve(env, amount=amount * USD, reserved_at=JAN + timedelta(days=day))
        _settle(env, purchase, JAN + timedelta(days=day))
        made.append(purchase)
    first, second, third = made
    r = env["client"].get(
        f"{API}/purchases", headers=env["reader"], params={**WEEK, "sort": "amount", "order": "desc", "limit": 3}
    )
    body = r.json()
    assert body["sort"] == "amount" and body["order"] == "desc"
    tied = sorted([first["id"], second["id"]], reverse=True)
    assert [p["id"] for p in body["purchases"]] == [third["id"], *tied]


def test_agents_listing_for_reader(env, chain):
    _agent(env, "a2", "Scout")
    purchase = _reserve(env, amount=USD, reserved_at=JAN)
    _attribute(env, purchase, agent="a2")
    r = env["client"].get(f"{API}/agents", headers=env["reader"])
    assert r.status_code == 200, r.text
    assert r.json() == [
        {"id": "a2", "name": "Scout", "deleted": False},
        {"id": "a1", "name": None, "deleted": True},
    ]
    found = env["client"].get(f"{API}/agents", headers=env["reader"], params={"q": "sco"}).json()
    assert [a["id"] for a in found] == ["a2"]
    assert env["client"].get(f"{API}/agents", headers=env["owner"]).status_code == 403


def test_merchant_directory_joins_names(env, chain):
    from src.repositories import wallet_finance_repo

    _agent(env, "a1", "Scout")
    env["repo"].update_merchant(env["merchant"]["id"], "blocked", "spam", None, None, by="fin1")
    row = next(m for m in wallet_finance_repo().merchant_directory() if m["id"] == env["merchant"]["id"])
    assert row["first_seen_agent_name"] == "Scout" and row["first_seen_agent_exists"] is True
    assert row["status_changed_by_name"] == "Fin" and row["status_changed_by_email"] == "fin@test.com"
    assert row["status_changed_by_exists"] is True and row["origin"] == "https://m.example"


def test_non_reader_403(env, chain):
    for path in ("trend", "top?dimension=merchant", "agents"):
        r = env["client"].get(f"{API}/{path}", headers=env["owner"])
        assert r.status_code == 403, path
    for headers in (env["fin"], env["reader"], env["admin"]):
        assert env["client"].get(f"{API}/trend", headers=headers).status_code == 200


def test_duckdb_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("trend", "top?dimension=merchant", "agents"):
        r = client.get(f"{API}/{path}", headers=headers)
        assert r.status_code == 501, path
        assert r.json()["error"] == "requires_postgres_backend"
