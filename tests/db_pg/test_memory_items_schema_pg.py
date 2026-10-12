from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_the_migration_creates_the_item_and_proposal_tables(pg_engine_with_schema):
    tables = set(sa.inspect(pg_engine_with_schema).get_table_names())
    assert {
        "memory_items",
        "memory_item_revisions",
        "memory_item_domains",
        "improvement_proposals",
        "improvement_proposal_evidence",
    } <= tables
    assert _columns(pg_engine_with_schema, "memory_items") >= {
        "id",
        "status",
        "current_revision",
        "provenance",
        "verification",
        "legacy_required",
        "created_at",
        "updated_at",
        "retired_at",
    }
    assert _columns(pg_engine_with_schema, "memory_item_revisions") >= {
        "id",
        "item_id",
        "revision",
        "title",
        "statement",
        "entities",
        "audience",
        "proposal_id",
        "created_by",
        "created_at",
    }
    assert _columns(pg_engine_with_schema, "improvement_proposals") >= {
        "id",
        "target_kind",
        "action",
        "target_id",
        "status",
        "subject",
        "payload",
        "support_distinct_users",
        "directive_findings",
        "policy_decision",
        "decided_by",
        "decided_at",
        "decision_note",
        "created_by",
        "created_at",
        "updated_at",
    }
    assert _columns(pg_engine_with_schema, "improvement_proposal_evidence") >= {
        "id",
        "proposal_id",
        "evidence_kind",
        "evidence_key",
        "source",
        "thread_id",
        "user_id",
        "signal_kind",
        "statement",
        "evidence_quote",
        "conversation_end",
        "legacy_item_id",
        "created_at",
    }


def test_the_migration_matches_the_models(pg_engine_with_schema):
    import src.models  # noqa: F401
    from src.db_pg import Base

    for name in (
        "memory_items",
        "memory_item_revisions",
        "memory_item_domains",
        "improvement_proposals",
        "improvement_proposal_evidence",
    ):
        model_cols = {c.name for c in Base.metadata.tables[name].columns}
        assert model_cols == _columns(pg_engine_with_schema, name), name
