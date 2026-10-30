"""Perf regression: ``GET /library/{slug}`` (the collection detail page)
renders a bounded Facts section for a collection with many claims —
TCRD-296 gap #78, the detail-page counterpart to
``test_library_index_perf.py``'s round 1-4 guards on the INDEX.

Production measurement, 2026-09-04: a collection with 282k files / 14.3M
chunks / 2.4M claims / 552k facts cost ~5.9s server-side per detail render
(``?page=2`` of the Files section cost the same again), almost entirely
``collection_graph_summary`` re-deriving the SAME per-caller candidate set
FOUR times per call (type breakdown, page, two review-item candidate
queries) — see ``src/repositories/graph_pg.py::collection_graph_summary``'s
own docstring for the fix: one combined statement sharing a single
``visible``/``candidates`` CTE, ``approximate_counts_for_collections`` for
an admin's total, and a short-TTL cache (``app/web/router.py``,
``_cached_collection_facts_summary``) so the Files section's OWN pager
(``?files_page=``) never re-triggers the facts query at all.

Round 2, 2026-09-08: those fixes cut the query but did not move it off the
page's critical path — a fresh production measurement on a 292k-file /
805k-fact collection still showed 4.9s of a 6.2s render inside it, sampled
directly from ``pg_stat_activity`` mid-request. The section is now fetched
after paint from ``GET /api/library/collections/{slug}/facts``, so the
assertions below target that endpoint, and
``test_library_detail_page_runs_no_graph_query`` pins the page API's own
freedom from it.
"""

from __future__ import annotations

import sqlalchemy as sa

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.db_pg.test_graph_read_pg import (
    _make_group_with_grant,
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
)

N_FACTS = 5000
#: > `_FILES_SECTION_PAGE_SIZE` (25, `app/web/router.py`) so the Files
#: section genuinely has a second page for the cache test below.
N_EXTRA_FILES = 30


def _seed_many_claims_collection(pg_engine, *, collection_id: str, owner: str) -> None:
    """One collection, one claim-carrying file, `N_FACTS` facts each with
    one claim on that file, plus `N_EXTRA_FILES` claim-free files so the
    Files section pages past `?files_page=1`. Bulk SQL (not the repo's
    one-row-at-a-time write path) since this is test setup, matching
    `test_library_index_perf.py::_seed_facet_graph`'s own pattern."""
    _seed_uploader(owner)
    _seed_collection(collection_id=collection_id, created_by=owner)
    _seed_corpus_file(corpus_id=collection_id, file_id=f"{collection_id}_cf0")

    extra_files = [
        {
            "id": f"{collection_id}_cf_extra_{i}",
            "corpus_id": collection_id,
            "filename": f"extra-{i}.md",
            "sha256": f"sha_extra_{collection_id}_{i}",
        }
        for i in range(N_EXTRA_FILES)
    ]
    facts = [{"id": f"{collection_id}_fact_{i}", "type": "engagement"} for i in range(N_FACTS)]
    claims = [
        {
            "id": f"{collection_id}_claim_{i}",
            "fact_id": f"{collection_id}_fact_{i}",
            "corpus_file_id": f"{collection_id}_cf0",
            "corpus_id": collection_id,
            "file_sha256": "sha1",
            "quote": f"evidence {i}",
            "quote_hash": f"qh_{collection_id}_{i}",
        }
        for i in range(N_FACTS)
    ]
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256) "
                "VALUES (:id, :corpus_id, :filename, :sha256)"
            ),
            extra_files,
        )
        conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES (:id, :type)"), facts)
        conn.execute(
            sa.text(
                "INSERT INTO claims (id, fact_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash) "
                "VALUES (:id, :fact_id, :corpus_file_id, :corpus_id, :file_sha256, :quote, :quote_hash)"
            ),
            claims,
        )


def _capture_statements(engine):
    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    return statements, _capture


def test_library_detail_admin_skips_exact_visibility_cte(tmp_path, monkeypatch, pg_engine):
    """Admin render: `collection_graph_summary` must never run the exact,
    audience-gated per-caller CTE branch — `endpoint_claims` is the SQL
    fragment `_visible_nodes_for_corpus_cte` only ever emits OUTSIDE its
    `is_admin and not all_evidence` fast path (see that method's own
    docstring), so its absence is a precise proxy for "the membership-
    indexed admin fast path ran, not the exact one". The combined
    statement (type counts / page / both review-item candidate sets,
    sharing ONE `visible` CTE) must also run exactly once — never the
    pre-fix four separate round trips."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    from app.web.router import _reset_facts_summary_cache

    _reset_facts_summary_cache()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_many_claims_collection(pg_engine, collection_id="col_detail_admin", owner="uploader1")

    import src.db_pg as db_pg

    engine = db_pg.get_engine()
    statements, capture = _capture_statements(engine)
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        resp = client.get("/api/library/collections/col_detail_admin/facts", headers={"Authorization": f"Bearer {admin_token}"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert resp.status_code == 200, resp.text

    exact_cte_statements = [s for s in statements if "endpoint_claims" in s]
    assert not exact_cte_statements, (
        f"admin render ran the exact per-caller visibility CTE {len(exact_cte_statements)} time(s), expected 0"
    )
    combined_statements = [s for s in statements if "sv_candidates_cte" in s]
    assert len(combined_statements) == 1, (
        f"expected collection_graph_summary's combined statement exactly once, found {len(combined_statements)}"
    )


def test_library_detail_admin_type_counts_skip_facts_join_when_maintained(tmp_path, monkeypatch, pg_engine):
    """TCRD-296 gap #81 — the type-counts fast path's own regression. Once
    `node_collection_type_counts` is populated, the admin render must not
    run the facts-joining `GROUP BY f.type` aggregate at all: production
    measurement, 2026-09-05, 4.5-4.8s on a 291k-file/801k-fact collection —
    a `Parallel Seq Scan` of the whole `facts` table hash-joined to
    `node_collection_membership` to produce a 27-row breakdown. Must fail
    BEFORE the fast path exists (the pre-fix code always ran this
    aggregate, regardless of whether a maintained table existed)."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    from app.web.router import _reset_facts_summary_cache

    _reset_facts_summary_cache()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_many_claims_collection(pg_engine, collection_id="col_detail_typecounts", owner="uploader1")

    from src.repositories import graph_repo

    graph_repo().rebuild_collection_stats(corpus_ids=["col_detail_typecounts"])

    import src.db_pg as db_pg

    engine = db_pg.get_engine()
    statements, capture = _capture_statements(engine)
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        resp = client.get("/api/library/collections/col_detail_typecounts/facts", headers={"Authorization": f"Bearer {admin_token}"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert resp.status_code == 200, resp.text

    type_join_statements = [s for s in statements if "GROUP BY f.type" in s]
    assert not type_join_statements, (
        f"admin render ran the facts-joining type_counts aggregate {len(type_join_statements)} time(s) "
        f"even though node_collection_type_counts is populated"
    )
    # And the numbers must still be right.
    assert f"{N_FACTS} engagements" in resp.json()["section"]["type_counts"]


def test_library_detail_non_admin_runs_exact_cte_at_most_once(tmp_path, monkeypatch, pg_engine):
    """Non-admin render: the exact per-caller CTE branch (`endpoint_claims`)
    legitimately runs — RBAC narrowing genuinely needs it — but at most
    ONCE per render, not once per sub-query the way it used to."""
    from app.auth.jwt import create_access_token
    from app.web.router import _reset_facts_summary_cache

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    _reset_facts_summary_cache()
    client, _admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_many_claims_collection(pg_engine, collection_id="col_detail_nonadmin", owner="uploader1")
    _make_group_with_grant(
        pg_engine,
        group_name="group-detail-nonadmin",
        collection_id="col_detail_nonadmin",
        member_user_id="analyst1",
    )
    analyst_token = create_access_token("analyst1", "analyst@test.com")

    import src.db_pg as db_pg

    engine = db_pg.get_engine()
    statements, capture = _capture_statements(engine)
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        resp = client.get("/api/library/collections/col_detail_nonadmin/facts", headers={"Authorization": f"Bearer {analyst_token}"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert resp.status_code == 200, resp.text

    exact_cte_statements = [s for s in statements if "endpoint_claims" in s]
    assert len(exact_cte_statements) <= 1, (
        f"non-admin render ran the exact per-caller visibility CTE {len(exact_cte_statements)} times, expected <= 1"
    )


def test_library_detail_files_pagination_is_cache_hit_no_graph_statements(tmp_path, monkeypatch, pg_engine):
    """Paging the Files section must not touch the fact graph at all once
    the Facts fragment's cache is warm (`_cached_collection_facts_summary`).
    The Files pager re-renders the page and re-requests the fragment without
    ever changing `facts_page`, so a cold re-fetch on every click was the
    other half of the production regression — and it stays a regression now
    that the fragment is what gets re-requested."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    from app.web.router import _reset_facts_summary_cache

    _reset_facts_summary_cache()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_many_claims_collection(pg_engine, collection_id="col_detail_cache", owner="uploader1")

    warm = client.get("/api/library/collections/col_detail_cache/facts", headers={"Authorization": f"Bearer {admin_token}"})
    assert warm.status_code == 200, warm.text

    import src.db_pg as db_pg

    engine = db_pg.get_engine()
    statements, capture = _capture_statements(engine)
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        resp = client.get(
            "/api/library/collections/col_detail_cache?files_page=2", headers={"Authorization": f"Bearer {admin_token}"}
        )
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert resp.status_code == 200, resp.text

    graph_statements = [
        s for s in statements if "sv_candidates_cte" in s or "endpoint_claims" in s or "graph_collection_stats" in s
    ]
    assert not graph_statements, (
        f"?files_page=2 with a warm facts cache ran {len(graph_statements)} graph statement(s), expected 0: "
        f"{graph_statements[:2]}"
    )


def test_library_detail_non_admin_parity_on_small_fixture(tmp_path, monkeypatch, pg_engine):
    """A small fixture, still exercised through the exact (non-admin) CTE
    path — output parity with the pre-refactor behavior already proven at
    the repo layer (``tests/db_pg/test_graph_read_pg.py``), now asserted at
    the HTTP layer since the route goes through the TTL cache and the
    combined statement."""
    from app.auth.jwt import create_access_token
    from app.web.router import _reset_facts_summary_cache

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    _reset_facts_summary_cache()
    client, _admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_detail_small", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_detail_small", file_id="cf_small_1")
    _make_group_with_grant(
        pg_engine,
        group_name="group-detail-small",
        collection_id="col_detail_small",
        member_user_id="analyst1",
    )

    import src.db_pg as db_pg
    from src.repositories.graph_pg import GraphPgRepository

    repo = GraphPgRepository(db_pg.get_engine())
    fact_id = repo.create_node(type="engagement")
    repo.add_alias(
        fact_id=fact_id, type="engagement", natural_key="engagement:acme-renewal", corpus_id="col_detail_small"
    )
    repo.add_claim(
        fact_id=fact_id,
        corpus_file_id="cf_small_1",
        corpus_id="col_detail_small",
        file_sha256="sha1",
        quote="Renewal signed.",
    )

    analyst_token = create_access_token("analyst1", "analyst@test.com")
    resp = client.get("/api/library/collections/col_detail_small/facts", headers={"Authorization": f"Bearer {analyst_token}"})
    assert resp.status_code == 200, resp.text
    section = resp.json()["section"]
    assert section["type_counts"] == ["1 engagement"]
    [fact] = section["facts"]
    # Shown as a name, not as the graph's slug id (TEAG-237).
    assert fact["name"] == "Acme Renewal"
    assert fact["claim_count"] == 1


def test_library_detail_page_runs_no_graph_query(tmp_path, monkeypatch, pg_engine):
    """The page itself must not touch the fact graph AT ALL — that is the
    whole point of deferring the section. Before this, `library_detail`
    derived the summary inline and every reader paid for it before seeing
    anything; now the page renders a placeholder pointing at the fragment
    route and the graph is read only once the browser asks.

    Cache deliberately reset first: a warm cache would make this pass even
    if the route still called through, which is exactly the vacuous green
    this guard exists to avoid."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    from app.web.router import _reset_facts_summary_cache

    _reset_facts_summary_cache()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_many_claims_collection(pg_engine, collection_id="col_detail_lazy", owner="uploader1")

    import src.db_pg as db_pg

    engine = db_pg.get_engine()
    statements, capture = _capture_statements(engine)
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        resp = client.get("/api/library/collections/col_detail_lazy", headers={"Authorization": f"Bearer {admin_token}"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert resp.status_code == 200, resp.text

    graph_statements = [
        s for s in statements if "sv_candidates_cte" in s or "endpoint_claims" in s or "fact_collection" in s
    ]
    assert not graph_statements, (
        f"the detail page ran {len(graph_statements)} fact-graph statement(s), expected 0 — "
        f"the Facts section is supposed to be fetched separately: {graph_statements[:2]}"
    )

    assert resp.json()["facts_available"] is True
    assert f"{N_FACTS} engagements" not in resp.text


def test_library_facts_fragment_is_empty_for_a_collection_with_no_facts(tmp_path, monkeypatch, pg_engine):
    """An empty body, never a heading with nothing under it. The inline
    version rendered no section at all for a collection with no readable
    facts, and the lazy one has to reach the same DOM — the client removes
    the placeholder only if what comes back is blank."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    from app.web.router import _reset_facts_summary_cache

    _reset_facts_summary_cache()
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_detail_nofacts", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_detail_nofacts", file_id="cf_nofacts_1")

    resp = client.get("/api/library/collections/col_detail_nofacts/facts", headers={"Authorization": f"Bearer {admin_token}"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["section"] is None, f"expected no section, got {resp.text[:200]!r}"


def test_library_facts_fragment_404s_for_a_collection_the_caller_cannot_read(tmp_path, monkeypatch, pg_engine):
    """Same 404-for-missing-and-for-forbidden contract as the page, so the
    fragment cannot be used to probe which collections exist."""
    from app.auth.jwt import create_access_token

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "true")
    from app.web.router import _reset_facts_summary_cache

    _reset_facts_summary_cache()
    client, _admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _seed_many_claims_collection(pg_engine, collection_id="col_detail_private", owner="uploader1")

    outsider = create_access_token("analyst1", "analyst@test.com")
    resp = client.get("/api/library/collections/col_detail_private/facts", headers={"Authorization": f"Bearer {outsider}"})
    assert resp.status_code == 404, resp.text
    resp_missing = client.get("/api/library/collections/col_does_not_exist/facts", headers={"Authorization": f"Bearer {outsider}"})
    assert resp_missing.status_code == 404
