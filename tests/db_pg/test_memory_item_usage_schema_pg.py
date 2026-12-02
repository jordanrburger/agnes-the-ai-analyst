from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_the_usage_table_exists_with_its_key(pg_engine_with_schema):
    inspector = sa.inspect(pg_engine_with_schema)
    assert "memory_item_usage" in inspector.get_table_names()
    columns = {c["name"] for c in inspector.get_columns("memory_item_usage")}
    assert columns == {"source", "thread_id", "item_id", "revision", "kind", "user_id", "first_seen_at", "test_run_id"}
    assert inspector.get_pk_constraint("memory_item_usage")["constrained_columns"] == [
        "source",
        "thread_id",
        "item_id",
        "revision",
        "kind",
    ]
    fks = inspector.get_foreign_keys("memory_item_usage")
    assert [(fk["referred_table"], fk["options"].get("ondelete")) for fk in fks] == [("memory_items", "CASCADE")]


def test_an_unknown_kind_is_refused(pg_engine_with_schema):
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, status, current_revision, provenance) "
                "VALUES ('mem_k', 'active', 1, 'proposal')"
            )
        )
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine_with_schema.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind) "
                    "VALUES ('chat', 't1', 'mem_k', 1, 'liked')"
                )
            )
