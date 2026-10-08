from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo()


def _signal(user, thread, statement="Bench means the is_bench flag."):
    return {
        "evidence_kind": "signal",
        "source": "chat",
        "thread_id": thread,
        "user_id": user,
        "signal_kind": "user_taught",
        "statement": statement,
        "evidence_quote": "bench is the is_bench flag",
        "conversation_end": datetime(2026, 10, 1, tzinfo=UTC),
    }


def _payload(domains=("md_finance",)):
    return {
        "title": "definition of bench",
        "statement": "Bench means the is_bench flag.",
        "entities": ["is_bench"],
        "audience": "all",
        "domain_ids": list(domains),
    }


def test_support_counts_distinct_users_not_conversations(repo):
    proposal = repo.create(
        action="create",
        subject="definition of bench",
        payload=_payload(),
        created_by="improvement-agent",
        evidence=[_signal("u1", "c1"), _signal("u1", "c2")],
    )
    assert proposal["status"] == "unverified"
    assert proposal["support_distinct_users"] == 1
    added = repo.add_evidence(proposal["id"], [_signal("u2", "c3"), _signal("u1", "c1")])
    assert added == 1
    stored = repo.get(proposal["id"])
    assert stored["support_distinct_users"] == 2
    assert len(stored["evidence"]) == 3


def test_an_unknown_action_is_refused(repo):
    with pytest.raises(ValueError, match="unknown_action"):
        repo.create(action="merge", subject="s", payload=_payload())


def test_listing_by_domain_hides_unassigned_unless_asked(repo):
    finance = repo.create(action="create", subject="a", payload=_payload(("md_finance",)))
    data = repo.create(action="create", subject="b", payload=_payload(("md_data",)))
    unassigned = repo.create(action="create", subject="c", payload=_payload(()))
    ids = lambda rows: {r["id"] for r in rows}
    assert ids(repo.list()) == {finance["id"], data["id"], unassigned["id"]}
    assert ids(repo.list(domain_ids=["md_finance"], include_unassigned=False)) == {finance["id"]}
    assert ids(repo.list(status="unverified", domain_ids=["md_data"], include_unassigned=True)) == {
        data["id"],
        unassigned["id"],
    }


def test_listing_by_domain_tolerates_a_null_domain_ids_payload(repo):
    payload = _payload()
    payload["domain_ids"] = None
    nulled = repo.create(action="create", subject="d", payload=payload)
    assert nulled["id"] in {r["id"] for r in repo.list(domain_ids=["md_finance"], include_unassigned=True)}
    assert nulled["id"] not in {r["id"] for r in repo.list(domain_ids=["md_finance"], include_unassigned=False)}


def test_lock_returns_the_row_whatever_its_status(repo):
    proposal = repo.create(action="create", subject="s", payload=_payload())
    from src.repositories import memory_items_repo

    with memory_items_repo().transaction() as conn:
        locked = repo.lock(proposal["id"], conn=conn)
        assert locked["id"] == proposal["id"]
        repo.mark_decided(
            proposal["id"],
            status="rejected",
            decided_by="admin1",
            note="duplicate",
            policy_decision="review",
            payload=locked["payload"],
            directive_findings=[],
            conn=conn,
        )
    with memory_items_repo().transaction() as conn:
        assert repo.lock(proposal["id"], conn=conn)["status"] == "rejected"
        assert repo.lock("prop_missing", conn=conn) is None
    stored = repo.get(proposal["id"])
    assert stored["status"] == "rejected"
    assert stored["decided_by"] == "admin1"
    assert stored["decision_note"] == "duplicate"
