from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.repositories.memory_item_usage_pg import DELIVERED, RETRIEVED

pytestmark = pytest.mark.pg


@pytest.fixture
def repos(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import memory_domains_repo, memory_item_usage_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    items = memory_items_repo()
    for item_id in ("mem_a", "mem_b", "mem_c"):
        items.create_item(
            item_id=item_id,
            title=item_id,
            statement=f"{item_id} statement",
            entities=[],
            scope="all",
            domain_ids=["md_finance"],
            provenance="proposal",
            proposal_id=None,
            created_by="u1",
        )
    return memory_item_usage_repo(), pg_engine_with_schema


def test_recording_is_idempotent_per_thread_item_revision_and_kind(repos):
    usage, _ = repos
    assert (
        usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_a", 1), ("mem_a", 1)], user_id="u1")
        == 1
    )
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_a", 1)], user_id="u1") == 0
    assert usage.record(source="chat", thread_id="t1", kind="retrieved", refs=[("mem_a", 1)], user_id="u1") == 1
    rows = usage.list_for_thread("chat", "t1", reader=MemoryReader.organisation())
    assert [(r["kind"], r["item_id"], r["revision"], r["user_id"]) for r in rows] == [
        ("delivered", "mem_a", 1, "u1"),
        ("retrieved", "mem_a", 1, "u1"),
    ]


def test_an_unknown_item_is_skipped_not_raised(repos):
    usage, _ = repos
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_gone", 1), ("mem_b", 1)]) == 1
    assert [r["item_id"] for r in usage.list_for_thread("chat", "t1", reader=MemoryReader.organisation())] == ["mem_b"]


def test_an_empty_or_unthreaded_record_writes_nothing(repos):
    usage, _ = repos
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[]) == 0
    assert usage.record(source="chat", thread_id="", kind="delivered", refs=[("mem_a", 1)]) == 0


def test_an_unknown_kind_raises(repos):
    usage, _ = repos
    with pytest.raises(ValueError, match="unknown_usage_kind:liked"):
        usage.record(source="chat", thread_id="t1", kind="liked", refs=[("mem_a", 1)])


def test_recent_use_counts_distinct_conversations_inside_the_window(repos):
    usage, engine = repos
    usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t1", kind="retrieved", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t2", kind="delivered", refs=[("mem_a", 1)])
    usage.record(source="analyst", thread_id="t2", kind="delivered", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t3", kind="delivered", refs=[("mem_b", 1)])
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_item_usage SET first_seen_at = :old WHERE item_id = 'mem_b'"),
            {"old": datetime.now(UTC) - timedelta(days=90)},
        )
    usage.record(source="chat", thread_id="t4", kind="delivered", refs=[("mem_c", 1)])
    since = datetime.now(UTC) - timedelta(days=30)
    counts = usage.recent_use_counts(
        ["mem_a", "mem_b", "mem_c"], since=since, kinds=(DELIVERED, RETRIEVED), reader=MemoryReader.organisation()
    )
    assert counts == {"mem_a": 3, "mem_c": 1}
    default = usage.recent_use_counts(["mem_a", "mem_b", "mem_c"], since=since, reader=MemoryReader.organisation())
    assert default == {"mem_a": 1}
    assert "mem_c" not in default
    assert usage.recent_use_counts([], since=datetime.now(UTC), reader=MemoryReader.organisation()) == {}


def test_recent_use_counts_ignore_use_after_the_upper_bound(repos):
    usage, engine = repos
    usage.record(source="chat", thread_id="t1", kind="retrieved", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t2", kind="retrieved", refs=[("mem_a", 1)])
    started = datetime.now(UTC) - timedelta(days=1)
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_item_usage SET first_seen_at = :at WHERE thread_id = 't1'"),
            {"at": started - timedelta(hours=1)},
        )
    since = started - timedelta(days=30)
    assert usage.recent_use_counts(["mem_a"], since=since, until=started, reader=MemoryReader.organisation()) == {
        "mem_a": 1
    }
    assert usage.recent_use_counts(["mem_a"], since=since, reader=MemoryReader.organisation()) == {"mem_a": 2}
