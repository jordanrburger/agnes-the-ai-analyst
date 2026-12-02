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
