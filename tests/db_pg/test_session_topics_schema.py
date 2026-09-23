"""The four tables land together; this pins their shape and the two guards
that would otherwise surface as a red CI run rather than as a design choice."""

from src.db_pg import Base


def test_all_four_tables_are_registered():
    names = set(Base.metadata.tables)
    assert {
        "session_facet_embeddings",
        "session_topic_runs",
        "session_topics",
        "session_topic_assignments",
    } <= names


def test_composite_pk_tables_are_in_the_pk_columns_map():
    """Non-``id`` primary keys must be declared for the data-migration tool.

    ``tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map``
    enforces this globally; asserting it here too means THIS task fails rather
    than an unrelated suite three tasks later.
    """
    from scripts.migrate_duckdb_to_pg import _PK_COLUMNS

    assert _PK_COLUMNS["session_facet_embeddings"] == ["source", "thread_id"]
    assert _PK_COLUMNS["session_topics"] == ["run_id", "topic_id"]
    assert _PK_COLUMNS["session_topic_assignments"] == ["run_id", "source", "thread_id"]


def test_embeddings_cascade_from_session_facets():
    fks = list(Base.metadata.tables["session_facet_embeddings"].foreign_key_constraints)
    assert fks, "session_facet_embeddings must cascade from session_facets"
    assert all(fk.ondelete == "CASCADE" for fk in fks)


def test_revision_is_shipped():
    from pathlib import Path

    shipped = Path("migrations/shipped_revision_ids.txt").read_text().split()
    assert "0138_session_topics" in shipped
