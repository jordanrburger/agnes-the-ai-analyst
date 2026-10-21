"""Repository-level tests for ``share_requests`` (Track C6 — agent-sharing
approval queue).

PG-only, no DuckDB half to parametrize against (A3 ratchet) — see
``docs/migrations.md`` -> "Adding a PG-only feature".
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _repo(pg_engine_at_head):
    from src.repositories.share_requests_pg import ShareRequestsPgRepository

    return ShareRequestsPgRepository(pg_engine_at_head)


def _seed_group(pg_engine_at_head, group_id="grp1", name="Analysts"):
    import sqlalchemy as sa

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO user_groups (id, name, description, is_system, created_by) "
                "VALUES (:id, :name, 'test group', FALSE, 'test')"
            ),
            {"id": group_id, "name": name},
        )


def test_create_then_get(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head)
    row = repo.create(
        resource_type="agent",
        resource_id="agent1",
        requested_group_id="grp1",
        requested_by="owner1",
    )
    assert row["status"] == "pending"
    assert row["resource_type"] == "agent"
    assert row["resource_id"] == "agent1"
    assert row["requested_group_id"] == "grp1"
    assert row["requested_by"] == "owner1"
    assert row["decided_by"] is None
    assert row["decided_at"] is None

    fetched = repo.get(row["id"])
    assert fetched["id"] == row["id"]


def test_create_is_idempotent_for_a_pending_duplicate(pg_engine_at_head):
    """A double-submitted PUT must not queue two pending rows for the same
    (resource, group)."""
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head)
    first = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")
    second = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")
    assert first["id"] == second["id"]

    all_rows, total = repo.list_for_admin(status=["pending"])
    assert total == 1
    assert len(all_rows) == 1


def test_list_pending_for_resource(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "grp1", "A")
    _seed_group(pg_engine_at_head, "grp2", "B")
    repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")
    repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp2", requested_by="owner1")
    repo.create(resource_type="agent", resource_id="agent2", requested_group_id="grp1", requested_by="owner2")

    pending = repo.list_pending_for_resource("agent", "agent1")
    assert {p["requested_group_id"] for p in pending} == {"grp1", "grp2"}


def test_list_pending_for_resources_batches_and_skips_decided(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "grp1", "A")
    _seed_group(pg_engine_at_head, "grp2", "B")
    repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")
    decided = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp2", requested_by="owner1")
    repo.create(resource_type="agent", resource_id="agent2", requested_group_id="grp1", requested_by="owner2")
    repo.create(resource_type="agent", resource_id="agent3", requested_group_id="grp1", requested_by="owner3")
    repo.decide(decided["id"], status="rejected", decided_by="admin")

    rows = repo.list_pending_for_resources("agent", ["agent1", "agent2"])
    assert sorted((r["resource_id"], r["requested_group_id"]) for r in rows) == [
        ("agent1", "grp1"),
        ("agent2", "grp1"),
    ]
    assert repo.list_pending_for_resources("agent", []) == []


def test_withdraw_marks_pending_withdrawn_and_cannot_undo_a_decision(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "grp1", "A")
    _seed_group(pg_engine_at_head, "grp2", "B")
    req = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")

    out = repo.withdraw(req["id"], withdrawn_by="owner1")
    assert out is not None
    assert out["status"] == "withdrawn"
    assert out["decided_by"] == "owner1"
    assert repo.list_pending_for_resource("agent", "agent1") == []
    assert repo.withdraw(req["id"], withdrawn_by="owner1") is None

    approved = repo.create(
        resource_type="agent", resource_id="agent1", requested_group_id="grp2", requested_by="owner1"
    )
    repo.decide(approved["id"], status="approved", decided_by="admin")
    assert repo.withdraw(approved["id"], withdrawn_by="owner1") is None
    assert repo.get(approved["id"])["status"] == "approved"


def test_decide_approve_transitions_and_is_terminal(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head)
    row = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")

    decided = repo.decide(row["id"], status="approved", decided_by="admin1")
    assert decided["status"] == "approved"
    assert decided["decided_by"] == "admin1"
    assert decided["decided_at"] is not None

    # Deciding again is a no-op (guards against a double-click double-writing
    # the grant / flipping an already-approved request).
    again = repo.decide(row["id"], status="rejected", decided_by="admin2")
    assert again is None
    assert repo.get(row["id"])["status"] == "approved"


def test_decide_reject(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head)
    row = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")
    decided = repo.decide(row["id"], status="rejected", decided_by="admin1")
    assert decided["status"] == "rejected"


def test_decide_unknown_id_returns_none(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    assert repo.decide("does-not-exist", status="approved", decided_by="admin1") is None


def test_decide_invalid_status_raises(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head)
    row = repo.create(resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1")
    try:
        repo.decide(row["id"], status="pending", decided_by="admin1")
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for invalid decision status")


def test_list_for_admin_filters_by_status_and_paginates(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head)
    r1 = repo.create(resource_type="agent", resource_id="a1", requested_group_id="grp1", requested_by="o1")
    r2 = repo.create(resource_type="agent", resource_id="a2", requested_group_id="grp1", requested_by="o1")
    repo.decide(r1["id"], status="approved", decided_by="admin1")

    pending, total_pending = repo.list_for_admin(status=["pending"])
    assert total_pending == 1
    assert pending[0]["id"] == r2["id"]

    approved, total_approved = repo.list_for_admin(status=["approved"])
    assert total_approved == 1
    assert approved[0]["id"] == r1["id"]

    everything, total_all = repo.list_for_admin()
    assert total_all == 2


def test_decide_with_note_filters_and_mark_declines_seen(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "grp1", "A")
    _seed_group(pg_engine_at_head, "grp2", "B")
    rejected = repo.create(
        resource_type="agent", resource_id="agent1", requested_group_id="grp1", requested_by="owner1"
    )
    repo.create(resource_type="agent", resource_id="agent2", requested_group_id="grp2", requested_by="owner2")

    out = repo.decide(rejected["id"], status="rejected", decided_by="admin", note="Not for this group")
    assert out["note"] == "Not for this group"
    assert out["owner_seen_at"] is None

    rows, total = repo.list_for_admin(resource_type="agent", resource_id="agent1")
    assert total == 1 and rows[0]["id"] == rejected["id"]

    assert repo.mark_declines_seen("agent", "agent1", requested_by="someone-else") == 0
    assert repo.mark_declines_seen("agent", "agent1", requested_by="owner1") == 1
    assert repo.get(rejected["id"])["owner_seen_at"] is not None
    assert repo.mark_declines_seen("agent", "agent1", requested_by="owner1") == 0


def _seed_agent(pg_engine_at_head, agent_id, *, deleted=False):
    import sqlalchemy as sa

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug, deleted_at) "
                "VALUES (:id, 'owner1', :id, :id, CASE WHEN :d THEN now() ELSE NULL END)"
            ),
            {"id": agent_id, "d": deleted},
        )


def test_count_pending_counts_only_live_agents_in_one_query(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "grp1", "A")
    _seed_group(pg_engine_at_head, "grp2", "B")
    _seed_agent(pg_engine_at_head, "live1")
    _seed_agent(pg_engine_at_head, "gone1", deleted=True)
    for agent_id, gid in (("live1", "grp1"), ("live1", "grp2"), ("gone1", "grp1")):
        repo.create(resource_type="agent", resource_id=agent_id, requested_group_id=gid, requested_by="owner1")
    decided = repo.create(resource_type="agent", resource_id="live1", requested_group_id="grp1", requested_by="owner1")
    assert repo.count_pending_for_live_resources("agent") == 2
    repo.decide(decided["id"], status="rejected", decided_by="admin")
    assert repo.count_pending_for_live_resources("agent") == 1
    assert repo.oldest_pending_at("agent") is not None


def test_list_latest_per_group_returns_newest_request_and_scoped_dismissal(pg_engine_at_head):
    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "grp1", "A")
    _seed_group(pg_engine_at_head, "grp2", "B")
    first = repo.create(resource_type="agent", resource_id="a1", requested_group_id="grp1", requested_by="owner1")
    repo.decide(first["id"], status="rejected", decided_by="admin", note="no")
    other = repo.create(resource_type="agent", resource_id="a1", requested_group_id="grp2", requested_by="owner1")
    repo.decide(other["id"], status="rejected", decided_by="admin")
    latest = {r["requested_group_id"]: r for r in repo.list_latest_per_group("agent", ["a1"])}
    assert latest["grp1"]["status"] == "rejected"

    again = repo.create(resource_type="agent", resource_id="a1", requested_group_id="grp1", requested_by="owner1")
    latest = {r["requested_group_id"]: r for r in repo.list_latest_per_group("agent", ["a1"])}
    assert latest["grp1"]["id"] == again["id"] and latest["grp2"]["status"] == "rejected"

    assert repo.mark_declines_seen("agent", "a1", requested_by="owner1", requested_group_id="grp2") == 1
    assert repo.get(first["id"])["owner_seen_at"] is None
    assert repo.list_latest_per_group("agent", []) == []


def test_close_covered_by_everyone_withdraws_only_group_requests_everyone_already_reaches(pg_engine_at_head):
    import sqlalchemy as sa

    from src.repositories.share_requests_pg import COVERED_NOTE

    repo = _repo(pg_engine_at_head)
    _seed_group(pg_engine_at_head, "carrier", "Everyone")
    _seed_group(pg_engine_at_head, "fin", "Finance")
    covered = repo.create(resource_type="agent", resource_id="a1", requested_group_id="fin", requested_by="o1")
    everyone = repo.create(resource_type="agent", resource_id="a1", requested_group_id="carrier", requested_by="o1")
    elsewhere = repo.create(resource_type="agent", resource_id="a2", requested_group_id="fin", requested_by="o1")
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, scope) "
                "VALUES ('g1', 'carrier', 'agent', 'a1', 'everyone')"
            )
        )

    closed = repo.close_covered_by_everyone(carrier_group_id="carrier")

    assert [r["id"] for r in closed] == [covered["id"]]
    assert repo.get(covered["id"])["status"] == "withdrawn"
    assert repo.get(covered["id"])["note"] == COVERED_NOTE
    assert repo.get(covered["id"])["decided_by"] is None
    assert repo.get(everyone["id"])["status"] == "pending"
    assert repo.get(elsewhere["id"])["status"] == "pending"
    assert repo.close_covered_by_everyone(carrier_group_id="carrier") == []
