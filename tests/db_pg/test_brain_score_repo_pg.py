from __future__ import annotations

from decimal import Decimal

import pytest
import sqlalchemy as sa

from src.repositories.brain_score_pg import StaleExpectation

pytestmark = pytest.mark.pg


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import brain_score_repo

    return brain_score_repo()


def test_authoring_round_trip_and_stale_expectation(repo):
    s = repo.create_set("Finance month-end", "admin1")
    q1 = repo.add_question(s["id"], "Salaries of my reports?", None)
    q2 = repo.add_question(s["id"], "Revenue total?", {"metric_id": "revenue"})
    eva = repo.add_persona(s["id"], "u_eva", "Eva", None)
    checks = {"outcome": "answer", "kind": "number", "values": [], "known_wrong": [], "forbidden": [], "statements": []}
    e = repo.upsert_expectation(
        q1["id"], eva["id"], "386,500 CZK", checks, "Says 386,500 CZK.", "admin1", "edited", None
    )
    assert e["version"] == 1
    assert (
        repo.upsert_expectation(q1["id"], eva["id"], "386,600 CZK", checks, "Says 386,600 CZK.", "admin1", "edited", 1)[
            "version"
        ]
        == 2
    )
    with pytest.raises(StaleExpectation):
        repo.upsert_expectation(q1["id"], eva["id"], "x", checks, "x", "admin1", "edited", 1)
    with pytest.raises(StaleExpectation):
        repo.upsert_expectation(q1["id"], eva["id"], "x", checks, "x", "admin1", "edited", None)
    assert [h["version"] for h in repo.expectation_history(e["id"])] == [1, 2]
    assert [(x["expected_text"], x["checks"]) for x in repo.list_expectations(s["id"])] == [("386,600 CZK", checks)]
    repo.remove_expectation(q1["id"], eva["id"])
    assert repo.list_expectations(s["id"]) == []
    back = repo.upsert_expectation(q1["id"], eva["id"], "386,700 CZK", checks, "x", "admin1", "edited", None)
    assert back["id"] == e["id"] and [h["version"] for h in repo.expectation_history(e["id"])] == [1, 2, 3]
    repo.reorder_questions(s["id"], [q2["id"], q1["id"]])
    assert [q["id"] for q in repo.list_questions(s["id"])] == [q2["id"], q1["id"]]
    repo.archive_question(q2["id"])
    assert [q["id"] for q in repo.list_questions(s["id"])] == [q1["id"]]


def test_at_most_one_set_is_pinned(repo, pg_engine_with_schema):
    a, b, c = repo.create_set("A", "admin1"), repo.create_set("B", "admin1"), repo.create_set("C", "admin1")
    assert repo.headline_set()["id"] == a["id"]
    run, _ = repo.create_run(
        c["id"],
        started_by="admin1",
        started_by_token_kind="session",
        plan={},
        plan_hash="h",
        estimate_usd=Decimal("1"),
        budget_usd=Decimal("1"),
        idempotency_key="k",
        agnes_version="test",
    )
    repo.set_run_status(run["id"], "finished", finished_at=sa.func.now())
    assert repo.headline_set()["id"] == c["id"]
    repo.pin_set(b["id"])
    assert repo.headline_set()["id"] == b["id"] and repo.get_set(a["id"])["pinned"] is False
    with pytest.raises(sa.exc.IntegrityError), pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE brain_score_sets SET pinned = true WHERE id = :id"), {"id": a["id"]})
    repo.archive_set(b["id"])
    assert repo.headline_set()["id"] == c["id"]


def test_run_idempotency_reservation_and_slot_claims(repo):
    s = repo.create_set("A", "admin1")
    q = repo.add_question(s["id"], "Q?", None)
    p = repo.add_persona(s["id"], "u_eva", "Eva", None)
    args = dict(
        started_by="admin1",
        started_by_token_kind="session",
        plan={},
        plan_hash="h",
        estimate_usd=Decimal("4"),
        budget_usd=Decimal("10"),
        idempotency_key="k1",
        agnes_version="test",
    )
    run, created = repo.create_run(s["id"], **args)
    again, created_again = repo.create_run(s["id"], **args)
    assert (created, created_again, again["id"]) == (True, False, run["id"])
    assert repo.reserve(run["id"], Decimal("6")) is True
    assert repo.reserve(run["id"], Decimal("5")) is False
    repo.settle(run["id"], Decimal("6"), Decimal("2.5"))
    assert (repo.get_run(run["id"])["reserved_usd"], repo.get_run(run["id"])["cost_usd"]) == (
        Decimal("0"),
        Decimal("2.5"),
    )
    repo.create_slots(run["id"], [(q["id"], p["id"], 0), (q["id"], p["id"], 1)])
    repo.create_slots(run["id"], [(q["id"], p["id"], 0)])
    assert [repo.claim_next_slot(run["id"], p["id"])["repeat_index"] for _ in range(2)] == [0, 1]
    assert repo.claim_next_slot(run["id"], p["id"]) is None


def test_an_account_merge_archives_the_merged_accounts_people(repo):
    from src import db_pg
    from src.accounts.merge import _archive_brain_score_people

    s = repo.create_set("Merge", "admin1")
    kept = repo.add_persona(s["id"], "u_dup", "Dup", None)
    other = repo.add_persona(s["id"], "u_main", "Main", None)
    with db_pg.get_engine().begin() as conn:
        assert _archive_brain_score_people(conn, "u_dup") == 1
    merged = repo.get_persona(kept["id"])
    assert (merged["user_id"], merged["archived_at"] is not None) == ("u_dup", True)
    assert repo.get_persona(other["id"])["archived_at"] is None
