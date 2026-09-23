"""The compatibility views must serve the OUTGOING image's exact statements.

`0139_graph_vocabulary_rename` renames seven tables and leaves an
auto-updatable view under each old name, because role-split instances upgrade
by a sequential `/readyz`-gated rolling recreate: the previous image keeps
serving traffic against the new schema for the length of the rollout.

The load-bearing claim is that `INSERT ... ON CONFLICT` works through those
views. It was questioned in review on the grounds that "views expose no
inferable unique index", so it is pinned here rather than argued: PostgreSQL
rewrites an INSERT on an auto-updatable view onto its base relation BEFORE
conflict-target inference, so the base table's unique index is what resolves.
If a future change breaks that — replacing a view with a non-auto-updatable
one, say — ingest would start failing mid-rollout, which is exactly the
failure this migration exists to avoid.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


#: (old view name, the pre-rename statement, verbatim in spirit).
_LEGACY_WRITES = [
    ("facts", "INSERT INTO facts (id, type) VALUES ('f_compat','person')"),
    (
        "fact_aliases",
        "INSERT INTO fact_aliases (fact_id, type, natural_key) "
        "VALUES ('f_compat','person','compat-key') "
        "ON CONFLICT (type, natural_key) DO UPDATE SET fact_id = EXCLUDED.fact_id",
    ),
    (
        "fact_alias_sources",
        "INSERT INTO fact_alias_sources (type, natural_key, corpus_id) "
        "VALUES ('person','compat-key','c_compat') ON CONFLICT DO NOTHING",
    ),
    (
        "fact_collection_stats",
        "INSERT INTO fact_collection_stats (corpus_id, facts_count) VALUES ('c_compat', 1) "
        "ON CONFLICT (corpus_id) DO UPDATE SET facts_count = fact_collection_stats.facts_count + 1",
    ),
]


def test_every_renamed_table_still_answers_to_its_old_name(pg_engine_with_schema):
    """Each renamed table keeps a readable view under the pre-rename name."""
    import sqlalchemy as sa

    views = set(sa.inspect(pg_engine_with_schema).get_view_names())
    assert {
        "facts",
        "fact_aliases",
        "fact_alias_sources",
        "fact_collection_stats",
        "fact_collection_membership",
        "fact_collection_type_counts",
        "facts_ingest_runs",
    } <= views


def test_the_outgoing_images_writes_still_work_through_the_views(pg_engine_with_schema):
    """Including the upserts — the part review doubted."""
    import sqlalchemy as sa

    for _view, statement in _LEGACY_WRITES:
        with pg_engine_with_schema.begin() as conn:
            conn.execute(sa.text(statement))


def test_a_repeated_legacy_upsert_still_dedups(pg_engine_with_schema):
    """Conflict-target inference genuinely resolved, rather than the statement
    merely not raising: two identical upserts must leave ONE row."""
    import sqlalchemy as sa

    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("INSERT INTO facts (id, type) VALUES ('f_dedup','person')"))
    upsert = (
        "INSERT INTO fact_aliases (fact_id, type, natural_key) "
        "VALUES ('f_dedup','person','dedup-key') "
        "ON CONFLICT (type, natural_key) DO UPDATE SET fact_id = EXCLUDED.fact_id"
    )
    for _ in range(2):
        with pg_engine_with_schema.begin() as conn:
            conn.execute(sa.text(upsert))

    with pg_engine_with_schema.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT count(*) FROM node_aliases WHERE natural_key = 'dedup-key'")
        ).scalar()
    assert rows == 1, "the view's ON CONFLICT did not resolve onto the base table's unique index"


def test_a_write_through_the_old_name_lands_in_the_new_table(pg_engine_with_schema):
    """The view is a window onto `nodes`, not a second store."""
    import sqlalchemy as sa

    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("INSERT INTO facts (id, type) VALUES ('f_lands','org')"))
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT type FROM nodes WHERE id = 'f_lands'")).scalar() == "org"
