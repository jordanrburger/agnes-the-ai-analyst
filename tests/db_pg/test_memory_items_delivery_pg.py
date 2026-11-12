from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return improvement_proposals_repo(), memory_items_repo()


def _approve(proposals, *, action="create", target_id=None, users=("u1",), statement="Bench means the is_bench flag."):
    from src.corporate_memory.review import decide

    proposal = proposals.create(
        action=action,
        subject="definition of bench",
        target_id=target_id,
        payload={
            "title": "definition of bench",
            "statement": statement,
            "entities": [],
            "scope": "all",
            "domain_ids": ["md_finance"],
            "conflict_item_ids": [],
        },
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": f"c-{user}",
                "user_id": user,
                "statement": statement,
                "evidence_quote": "bench is the flag",
            }
            for user in users
        ],
    )
    return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]


def test_only_active_items_are_listed_for_delivery_in_id_order(store):
    proposals, items = store
    first = _approve(proposals)
    second = _approve(proposals, statement="Utilisation is billable hours over capacity.")
    items.retire(second["id"])
    listed = items.list_active_for_delivery(reader=MemoryReader.organisation())
    assert [i["id"] for i in listed] == [first["id"]]
    assert listed[0]["revision"] == 1
    assert listed[0]["domain_ids"] == ["md_finance"]
    assert listed[0]["statement"] == "Bench means the is_bench flag."


def test_support_counts_distinct_users_across_every_revision(store):
    proposals, items = store
    item = _approve(proposals, users=("u1", "u2"))
    _approve(proposals, action="update", target_id=item["id"], users=("u2", "u3"), statement="Bench is is_bench.")
    lonely = _approve(proposals, users=(), statement="A fact nobody evidenced.")
    assert items.support_counts([item["id"], lonely["id"]], reader=MemoryReader.organisation()) == {item["id"]: 3}
    assert items.support_counts([], reader=MemoryReader.organisation()) == {}
