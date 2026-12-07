from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.brain_testing.context import bind_test_run, every_test_run
from src.corporate_memory.scope import MemoryReader

pytestmark = pytest.mark.pg

RUN = "bsr_00000000000000aa"
ORG = MemoryReader.organisation()


@pytest.fixture
def repos(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import brain_test_data_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_hw", slug="hardware", name="Hardware")
    return memory_items_repo(), brain_test_data_repo()


def _create(items, item_id: str, statement: str):
    return items.create_item(
        item_id=item_id,
        title="warranty",
        statement=statement,
        entities=[],
        scope="all",
        domain_ids=["md_hw"],
        provenance="proposal",
        proposal_id=f"prop_{item_id}",
        created_by="u1",
    )


def test_a_runs_hidden_test_data_is_hidden_from_real_reads_and_deleted_with_its_data(repos):
    items, runs = repos
    now = datetime.now(UTC)
    runs.record(RUN, now=now)
    _create(items, "mem_real", "Hardware warranty is 24 months.")
    with bind_test_run(RUN):
        _create(items, "mem_test", "Hardware warranty is 12 months QX-7341.")

    assert items.get("mem_test", reader=ORG) is None
    assert items.list_revisions("mem_test", reader=ORG) == []
    assert items.existing_ids(["mem_real", "mem_test"], reader=ORG) == {"mem_real"}
    assert items.count(reader=ORG) == 1
    with bind_test_run(RUN):
        assert items.existing_ids(["mem_real", "mem_test"], reader=ORG) == {"mem_real", "mem_test"}
        assert items.get("mem_test", reader=ORG)["statement"].endswith("QX-7341.")
    with bind_test_run("bsr_00000000000000bb"):
        assert items.existing_ids(["mem_real", "mem_test"], reader=ORG) == {"mem_real"}
    with every_test_run():
        assert items.count(reader=ORG) == 2

    assert runs.tagged_row_counts(RUN) == {"memory_item_domains": 1, "memory_item_revisions": 1, "memory_items": 1}
    assert runs.expired(now=now + timedelta(days=8)) == [RUN]
    removed = runs.delete_data(RUN, deleted_by="admin-1", now=now)

    assert removed == {"memory_item_domains": 1, "memory_item_revisions": 1, "memory_items": 1}
    assert runs.tagged_row_counts(RUN) == {}
    assert runs.get(RUN)["deleted_at"] is not None
    assert runs.expired(now=now + timedelta(days=8)) == []
    with every_test_run():
        assert items.existing_ids(["mem_real", "mem_test"], reader=ORG) == {"mem_real"}


def test_a_run_holds_back_notifications_pushes_and_follow_up_jobs(repos):
    from app.notifications import publish_notification
    from src.push.service import PushIntent, enqueue
    from src.repositories import brain_test_held_repo, jobs_repo, notifications_inbox_repo

    _, runs = repos
    runs.record(RUN, now=datetime.now(UTC))
    card = {
        "kind": "decision_request",
        "title": "Decide the warranty",
        "event_key": "dr:1",
        "target_type": "decision_request",
        "target_id": "dr_1",
    }
    with bind_test_run(RUN):
        publish_notification("u_real", card)
        assert enqueue("u_real", PushIntent(kind="answer", session_id="c1", target_id="t1")) == 0
        assert jobs_repo().enqueue("brain-pages-sync", {}, idempotency_key="brain-pages-sync") is None

    assert notifications_inbox_repo().counts("u_real", ["decision_request"], []).get("needs_you", 0) == 0
    held = brain_test_held_repo().for_run(RUN)
    assert [(h["effect"], h["name"], h["recipient"], h["target_id"]) for h in held] == [
        ("notification", "decision_request", "u_real", "dr_1"),
        ("push", "answer", "u_real", "t1"),
        ("job", "brain-pages-sync", None, None),
    ]
    assert jobs_repo().enqueue("brain-pages-sync", {}, idempotency_key="brain-pages-sync") is not None
    assert runs.delete_data(RUN, deleted_by="admin-1", now=datetime.now(UTC)) == {"brain_test_held": 3}


def test_inside_a_run_real_rows_are_read_only_and_every_insert_is_tagged(repos):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    items, _ = repos
    _create(items, "mem_real", "Hardware warranty is 24 months.")
    with bind_test_run(RUN):
        _create(items, "mem_test", "Hardware warranty is 12 months QX-7341.")
        with pytest.raises(sa.exc.DBAPIError, match="cannot change a row of memory_items it did not write"):
            with get_engine().begin() as conn:
                conn.execute(sa.text("UPDATE memory_items SET status = 'retired' WHERE id = 'mem_real'"))
        with get_engine().begin() as conn:
            conn.execute(sa.text("UPDATE memory_items SET status = 'retired' WHERE id = 'mem_test'"))
            conn.execute(
                sa.text(
                    "INSERT INTO memory_item_dismissals (item_id, user_id, dismissed_at) "
                    "VALUES ('mem_real', 'u1', now())"
                )
            )
    with every_test_run(), get_engine().connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT id, status FROM memory_items")).all())
        stamped = conn.execute(sa.text("SELECT test_run_id FROM memory_item_dismissals")).scalar_one()
    assert rows == {"mem_real": "active", "mem_test": "retired"}
    assert stamped == RUN
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE memory_items SET status = 'retired' WHERE id = 'mem_real'"))


def test_a_run_that_corrects_a_real_fact_changes_only_its_own_copy(repos):
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    items, _ = repos
    proposals = improvement_proposals_repo()
    real, corrections = "Hardware warranty is 24 months.", ("Hardware warranty is 12 months.", "It is 18 months.")
    _create(items, "mem_real", real)
    _create(items, "mem_same", real)

    def propose(action, statement, **payload):
        return proposals.create(
            action=action,
            subject="warranty",
            target_id="mem_real",
            payload={"title": "warranty", "statement": statement, "scope": "all", **payload},
        )["id"]

    with bind_test_run(RUN):
        decide(propose("update", "Hardware warranty is 6 months."), decision="reject", actor_id="admin1")
        assert items.shadowed_ids(reader=ORG) == frozenset()
        for statement in corrections:
            proposal = propose("update", statement)
            item = decide(proposal, decision="approve", actor_id="admin1")["item"]
        shadow = item["id"]
        assert shadow != "mem_real"
        assert proposals.get(proposal, reader=ORG)["target_id"] == shadow
        settled = propose("resolve_conflict", corrections[-1], conflict_item_ids=["mem_real", "mem_same"])
        assert decide(settled, decision="approve", actor_id="admin1")["item"]["id"] == shadow
        assert items.shadowed_ids(reader=ORG) == {"mem_real", "mem_same"}
        assert [(row["id"], row["statement"]) for row in items.list_active_for_delivery(reader=ORG)] == [
            (shadow, corrections[-1])
        ]
        assert items.existing_ids(["mem_real", "mem_same", shadow], reader=ORG) == {shadow}
    assert items.get("mem_real", reader=ORG)["statement"] == real
    assert sorted(row["id"] for row in items.list_active_for_delivery(reader=ORG)) == ["mem_real", "mem_same"]
    with bind_test_run("bsr_00000000000000bb"):
        assert items.existing_ids(["mem_real", shadow], reader=ORG) == {"mem_real"}
