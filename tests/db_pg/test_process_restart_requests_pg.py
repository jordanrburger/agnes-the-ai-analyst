"""``process_restart_requests`` on Postgres — the repository and the admin
routes end to end (spec 2026-09-29).

PG-side by necessity: the table is Postgres-only (A3 ratchet), so there is no
DuckDB sibling to parametrize against. The DuckDB side's contract — the typed
501 — and the watcher/scheduler logic are in ``tests/test_process_restart.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from ._parity_sweep_util import build_seeded_client

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine_at_head):
    from src.repositories.process_restart_requests_pg import ProcessRestartRequestsPgRepository

    return ProcessRestartRequestsPgRepository(pg_engine_at_head)


def _age(pg_engine_at_head, request_id: int, seconds: int) -> None:
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE process_restart_requests "
                "SET requested_at = CURRENT_TIMESTAMP - make_interval(secs => :s) WHERE id = :id"
            ),
            {"s": seconds, "id": request_id},
        )


def test_create_and_read_back(repo):
    assert repo.latest_id() == 0
    row, retry = repo.create(target="scheduler", lane=None, requested_by="admin1", cooldown_seconds=120)
    assert retry == 0
    assert row["target"] == "scheduler" and row["lane"] is None and row["requested_by"] == "admin1"
    assert row["acks"] == [] and row["requested_at"]
    assert repo.latest_id() == row["id"]
    assert repo.get(row["id"]) == row
    assert repo.get(row["id"] + 1000) is None


def test_cooldown_per_target_and_lane(repo, pg_engine_at_head):
    first, _ = repo.create(target="worker", lane=None, requested_by="a", cooldown_seconds=120)
    again, retry = repo.create(target="worker", lane=None, requested_by="a", cooldown_seconds=120)
    assert again is None and 1 <= retry <= 120
    # A different lane or target is its own cooldown.
    lane_row, _ = repo.create(target="worker", lane="extraction", requested_by="a", cooldown_seconds=120)
    other, _ = repo.create(target="scheduler", lane=None, requested_by="a", cooldown_seconds=120)
    assert lane_row is not None and other is not None
    # Once the window has passed, the same target is accepted again.
    _age(pg_engine_at_head, first["id"], 121)
    later, retry = repo.create(target="worker", lane=None, requested_by="a", cooldown_seconds=120)
    assert later is not None and retry == 0


def test_list_after_latest_for_target_and_recent(repo):
    a, _ = repo.create(target="scheduler", lane=None, requested_by="x", cooldown_seconds=0)
    b, _ = repo.create(target="worker", lane=None, requested_by="x", cooldown_seconds=0)
    c, _ = repo.create(target="scheduler", lane=None, requested_by="x", cooldown_seconds=0)
    assert [r["id"] for r in repo.list_after(a["id"])] == [b["id"], c["id"]]
    assert repo.latest_for_target("scheduler")["id"] == c["id"]
    assert repo.latest_for_target("scheduler", after_id=c["id"]) is None
    assert repo.latest_for_target("api") is None
    assert [r["id"] for r in repo.list_recent(limit=2)] == [c["id"], b["id"]]


def test_ack_appends_with_database_timestamp(repo):
    row, _ = repo.create(target="api", lane=None, requested_by="x", cooldown_seconds=0)
    assert repo.ack(row["id"], {"process_id": "h:1", "roles": ["api"], "lanes": [], "outcome": "restarting"})
    assert repo.ack(row["id"], {"process_id": "h:2", "roles": ["api"], "lanes": [], "outcome": "skipped_unsupervised"})
    acks = repo.get(row["id"])["acks"]
    assert [a["process_id"] for a in acks] == ["h:1", "h:2"]
    assert all(a["acknowledged_at"] for a in acks)
    assert repo.ack(row["id"] + 1000, {"process_id": "h:3", "outcome": "restarting"}) is False


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_routes_round_trip(tmp_path, monkeypatch, pg_engine_at_head):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_at_head)
    h = _auth(admin_token)

    r = client.get("/api/admin/processes/restart-signal", params={"target": "scheduler"}, headers=h)
    assert r.status_code == 200, r.text
    baseline = r.json()["latest_id"]

    r = client.post("/api/admin/processes/restart", json={"target": "scheduler"}, headers=h)
    assert r.status_code == 202, r.text
    request_id = r.json()["request"]["id"]

    r = client.post("/api/admin/processes/restart", json={"target": "scheduler"}, headers=h)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1

    r = client.get("/api/admin/processes/restart-signal", params={"target": "scheduler", "after": baseline}, headers=h)
    assert r.json()["pending"]["id"] == request_id

    r = client.post(
        f"/api/admin/processes/restarts/{request_id}/ack",
        json={"process_id": "sched:1", "roles": ["scheduler"], "outcome": "restarting"},
        headers=h,
    )
    assert r.status_code == 200, r.text

    r = client.get("/api/admin/processes/restarts", headers=h)
    assert r.status_code == 200
    req = r.json()["requests"][0]
    assert req["id"] == request_id
    assert req["acks"][0]["process_id"] == "sched:1"
    assert req["acks"][0]["outcome"] == "restarting"

    from src.repositories import audit_repo

    rows, _cursor = audit_repo().query(action_prefix="process.restart.", limit=50)
    actions = {row["action"] for row in rows}
    assert {"process.restart.request", "process.restart.ack"} <= actions


def test_replicas_take_turns_until_each_serves_again(repo, pg_engine_at_head):
    row, _ = repo.create(target="api", lane=None, requested_by="admin", cooldown_seconds=0)
    rid = row["id"]

    def entry(pid):
        return {"process_id": pid, "roles": ["api"], "lanes": [], "outcome": "restarting"}

    assert repo.claim_turn(rid, entry("a:1"), turn_timeout_seconds=300) is True
    assert repo.claim_turn(rid, entry("b:1"), turn_timeout_seconds=300) is False
    assert repo.report_returned("a:1") == [rid]
    assert repo.report_returned("a:1") == []
    assert repo.claim_turn(rid, entry("b:1"), turn_timeout_seconds=300) is True
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE process_restart_requests SET acks = jsonb_set(acks, '{2,acknowledged_at}', "
                "to_jsonb(CURRENT_TIMESTAMP - interval '10 minutes')) WHERE id = :id"
            ),
            {"id": rid},
        )
    assert repo.claim_turn(rid, entry("c:1"), turn_timeout_seconds=300) is True
    assert repo.claim_turn(rid + 1000, entry("c:1"), turn_timeout_seconds=300) is None
    later, _ = repo.create(target="api", lane=None, requested_by="admin", cooldown_seconds=0)
    assert repo.claim_turn(later["id"], entry("a:1"), turn_timeout_seconds=300) is False
