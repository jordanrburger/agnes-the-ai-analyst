from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    from src.repositories import computers_repo

    yield computers_repo()
    db_pg.dispose()


def _make(repo, owner="u1", **kw):
    args = {"name": "c", "kind": "vm", "image": "img", "cpus": 2, "memory_mb": 4096, "disk_gb": 20, "is_default": False}
    args.update(kw)
    return repo.create(owner, **args)


def test_create_derives_identifiers(repo):
    row = _make(repo)
    assert len(row["id"]) == 32
    assert row["incus_name"] == f"agnes-c-{row['id'][:12]}"
    assert row["status"] == "stopped"
    assert row["allowed_origins"] == []
    assert repo.get(row["id"])["id"] == row["id"]


def test_one_default_per_owner(repo):
    _make(repo, is_default=True)
    with pytest.raises(IntegrityError):
        _make(repo, is_default=True)
    other = _make(repo, owner="u2", is_default=True)
    assert repo.get_default("u2")["id"] == other["id"]
    assert len(repo.list_for_owner("u1")) == 1


def test_update_rejects_unknown_fields(repo):
    row = _make(repo)
    assert repo.update(row["id"], status="running")["status"] == "running"
    with pytest.raises(ValueError):
        repo.update(row["id"], bogus=1)


def test_assignment_is_one_computer_per_agent(repo):
    a = _make(repo)
    b = _make(repo)
    repo.assign("agent1", a["id"], "u1")
    repo.assign("agent1", b["id"], "u1")
    assert repo.assignment("agent1")["computer_id"] == b["id"]
    assert repo.assignments_for(a["id"]) == []
    assert [r["agent_id"] for r in repo.assignments_for(b["id"])] == ["agent1"]
    repo.unassign("agent1")
    assert repo.assignment("agent1") is None


def test_delete_cascades_assignments(repo):
    a = _make(repo)
    repo.assign("agent1", a["id"], "u1")
    repo.delete(a["id"])
    assert repo.get(a["id"]) is None
    assert repo.assignment("agent1") is None


def test_any_started_needs_a_computer_that_ran(repo):
    box = _make(repo)
    assert repo.any_started() is False
    repo.touch(box["id"])
    assert repo.any_started() is True


def test_idle_since_filters_by_last_used_and_status(repo, pg_engine_at_head):
    old = _make(repo)
    fresh = _make(repo)
    stopped = _make(repo)
    never = _make(repo)
    for r in (old, fresh, never):
        repo.update(r["id"], status="running")
    repo.update(stopped["id"], status="stopped")
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("UPDATE computers SET last_used_at = now() - interval '2 hours' WHERE id IN (:a, :b)"),
            {"a": old["id"], "b": stopped["id"]},
        )
        conn.execute(
            sa.text("UPDATE computers SET created_at = now() - interval '3 hours' WHERE id = :a"),
            {"a": never["id"]},
        )
    repo.touch(fresh["id"])
    ids = {r["id"] for r in repo.idle_since(60)}
    assert ids == {old["id"], never["id"]}


def test_hand_waiting_sessions_are_the_fresh_open_requests(repo, pg_engine_at_head):
    fresh = _make(repo)
    stale = _make(repo)
    held = _make(repo)
    for row, session in ((fresh, "s-fresh"), (stale, "s-stale"), (held, "s-held")):
        repo.update(row["id"], hand_request_session_id=session, hand_request_reason="r")
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE computers SET hand_requested_at = now() WHERE id = :a"), {"a": fresh["id"]})
        conn.execute(
            sa.text("UPDATE computers SET hand_requested_at = now() - interval '2 hours' WHERE id IN (:a, :b)"),
            {"a": stale["id"], "b": held["id"]},
        )
        conn.execute(sa.text("UPDATE computers SET held_at = now() WHERE id = :a"), {"a": held["id"]})
    assert repo.hand_waiting_sessions(1800) == {"s-fresh", "s-held"}


def test_admit_start_holds_the_running_limit(repo):
    a = _make(repo)
    b = _make(repo)
    assert repo.admit_start(a["id"], 1)["status"] == "starting"
    assert repo.admit_start(b["id"], 1) is None
    assert repo.get(b["id"])["status"] == "stopped"
    assert repo.admit_start(a["id"], 1) is not None
    with pytest.raises(KeyError):
        repo.admit_start("0" * 32, 5)
