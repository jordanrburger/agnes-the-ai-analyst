"""The compatibility views must serve the OUTGOING image's exact statements.

`0165_graph_vocabulary_rename` renames seven tables and leaves an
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
    import sqlalchemy as sa

    for _view, statement in _LEGACY_WRITES:
        with pg_engine_with_schema.begin() as conn:
            conn.execute(sa.text(statement))

    with pg_engine_with_schema.connect() as conn:
        landed = tuple(
            conn.execute(sa.text(query)).scalar_one()
            for query in (
                "SELECT type FROM facts WHERE id = 'f_compat'",
                "SELECT fact_id FROM fact_aliases WHERE natural_key = 'compat-key'",
                "SELECT corpus_id FROM fact_alias_sources WHERE natural_key = 'compat-key'",
                "SELECT facts_count FROM fact_collection_stats WHERE corpus_id = 'c_compat'",
            )
        )
    assert landed == ("person", "f_compat", "c_compat", 1)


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
        rows = conn.execute(sa.text("SELECT count(*) FROM node_aliases WHERE natural_key = 'dedup-key'")).scalar()
    assert rows == 1, "the view's ON CONFLICT did not resolve onto the base table's unique index"


def test_a_write_through_the_old_name_lands_in_the_new_table(pg_engine_with_schema):
    """The view is a window onto `nodes`, not a second store."""
    import sqlalchemy as sa

    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("INSERT INTO facts (id, type) VALUES ('f_lands','org')"))
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT type FROM nodes WHERE id = 'f_lands'")).scalar() == "org"


# ── the incoming image must not need its own compatibility views ───────────


_COMPAT_VIEWS = (
    "facts",
    "fact_aliases",
    "fact_alias_sources",
    "fact_collection_stats",
    "fact_collection_membership",
    "fact_collection_type_counts",
    "facts_ingest_runs",
)


def test_the_repository_works_with_every_compatibility_view_dropped(pg_engine_with_schema):
    """The views carry the OUTGOING image through a rolling recreate. This
    repository is the INCOMING image, so it must never read one.

    Live review finding: `_reattach_correction` built its SQL with
    `live_table = "facts"` — the view, not `nodes`. It worked, because the
    view exists today, and would have failed the release the view is dropped,
    taking correction re-attachment (a legal-hold path, spec §3) with it. A
    grep cannot catch that class: `"facts"` is also a legitimate config key,
    a response key and a SharePoint state kind elsewhere in this repo. So the
    check is behavioural — drop every view and exercise the repository.
    """
    import sqlalchemy as sa

    from src.repositories.graph_pg import GraphPgRepository

    with pg_engine_with_schema.begin() as conn:
        for view in _COMPAT_VIEWS:
            conn.execute(sa.text(f"DROP VIEW IF EXISTS {view} CASCADE"))

    repo = GraphPgRepository(pg_engine_with_schema)
    caller = {"id": "compat_probe", "email": "compat_probe@test.com"}

    # FK prerequisites for a claim, seeded directly (this test is about the
    # views, not about the Collections write path).
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, name) VALUES ('u_compat','u@test.com','U') ON CONFLICT DO NOTHING")
        )
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) "
                "VALUES ('col_compat','compat','Compat','u_compat') ON CONFLICT DO NOTHING"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256) "
                "VALUES ('cf_compat','col_compat','cf_compat.md','sha_compat') ON CONFLICT DO NOTHING"
            )
        )

    node_id = repo.create_node(type="engagement", natural_key="engagement:compat-probe")
    repo.add_claim(
        fact_id=node_id,
        corpus_file_id="cf_compat",
        corpus_id="col_compat",
        file_sha256="sha_compat",
        quote="The compatibility probe exists.",
    )

    # Reads. A domain refusal (SubjectNotFound — this caller holds no grant)
    # is a PASS: it proves the SQL ran. Only a MISSING RELATION fails, which
    # is exactly "the repository read one of its own compatibility views".
    def _touches_no_view(label, fn, *args, **kwargs):
        import psycopg
        import sqlalchemy as sa_exc

        try:
            fn(*args, **kwargs)
        except sa_exc.exc.ProgrammingError as exc:  # pragma: no cover - the failure path
            if isinstance(exc.orig, psycopg.errors.UndefinedTable):
                raise AssertionError(f"{label} reads a compatibility view: {str(exc.orig).splitlines()[0]}") from exc
            raise
        except Exception:
            pass  # a domain-level refusal still proves the statement executed

    _touches_no_view("search", repo.search, caller, type="engagement")
    _touches_no_view("claims", repo.claims, caller, node_id)
    _touches_no_view("count_visible_nodes_by_type", repo.count_visible_nodes_by_type, caller)
    _touches_no_view("count_visible_edges_by_type", repo.count_visible_edges_by_type, caller)

    # the path the finding was actually about
    repo.upsert_correction(
        subject_kind="fact",
        subject_id="f_gone_missing",
        natural_keys={"aliases": ["engagement:compat-probe"]},
        verdict="restricted",
        reason="probe",
        decided_by="tester",
    )
    with pg_engine_with_schema.begin() as conn:
        reattached = repo._reattach_correction(
            conn,
            subject_kind="fact",
            subject_id=node_id,
            natural_key_probe="engagement:compat-probe",
        )
    assert reattached is not None, (
        "correction re-attachment found nothing with the views dropped — it is reading a view"
    )
    assert reattached["verdict"] == "restricted"
