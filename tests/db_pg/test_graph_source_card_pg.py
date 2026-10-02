"""The file-source source card (`app.web.router._sharepoint_pipeline_cell`,
spec §13.2 "Source card") — PG-only, since it reads through
``graph_ingest_runs_repo()`` and ``graph_repo()`` (both A3 ratchet PG-only).

DuckDB-side coverage (graceful degrade with no Postgres, certificate row,
"no connection yet") lives in ``tests/test_admin_data_sources_page.py`` —
same split every other facts surface in this repo uses.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_A = "col_a"
CORPUS_B = "col_b"
#: `scope_ids` (`app.web.router._sharepoint_pipeline_cell`) reads
#: `config.scopes[].collection_id` — the connection's OWN confirmed scopes,
#: not `graph_ingest_runs_repo().distinct_corpus_ids()` (retired). Every
#: test whose assertions depend on `scope_ids` resolving to both fixture
#: collections passes this.
_TWO_SCOPES = [
    {"source_scope_id": "s-a", "display_path": "A", "anonymize": False, "collection_id": CORPUS_A},
    {"source_scope_id": "s-b", "display_path": "B", "anonymize": False, "collection_id": CORPUS_B},
]


def _admin_user() -> dict:
    return {"id": "admin1", "email": "admin1@test.com"}


def pg_env_setup(tmp_path, monkeypatch, pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine)

    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="admin1", email="admin1@test.com", name="Admin")
    admin_gid = user_groups_repo().get_by_name("Admin")["id"]
    user_group_members_repo().add_member("admin1", admin_gid, source="test-fixture")
    return pg_engine


def _seed_collection(collection_id: str, created_by: str = "uploader1") -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": collection_id, "slug": collection_id, "name": collection_id, "by": created_by},
        )


def _seed_corpus_file(corpus_id: str, file_id: str, status: str = "indexed", sha256: str = "sha1") -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                "VALUES (:id, :corpus_id, :filename, :sha256, :status)"
            ),
            {"id": file_id, "corpus_id": corpus_id, "filename": f"{file_id}.md", "sha256": sha256, "status": status},
        )


def _fixture(pg_env) -> str:
    """Two collections (A, B), files in each with varied processing_status,
    one fact + one edge claimed in A, an ingest run touching both, and a
    grant on A only (B is left ungranted — the "collections with no group"
    case). Returns the fact's own id, for a caller that needs to act on it
    directly (e.g. a correction)."""
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="uploader1", email="uploader1@test.com", name="Uploader")
    _seed_collection(CORPUS_A)
    _seed_collection(CORPUS_B)
    _seed_corpus_file(CORPUS_A, "cf_a1", status="indexed")
    _seed_corpus_file(CORPUS_A, "cf_a2", status="processing")
    _seed_corpus_file(CORPUS_B, "cf_b1", status="needs_review")

    from src.repositories.graph_pg import GraphPgRepository
    import src.db_pg as db_pg

    facts_repo_ = GraphPgRepository(db_pg.get_engine())
    subj = facts_repo_.create_node(type="engagement")
    facts_repo_.add_claim(fact_id=subj, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Q1.")
    dst = facts_repo_.create_node(type="person")
    edge_id = facts_repo_.create_edge(src=subj, type="owned_by", dst=dst)
    facts_repo_.add_claim(edge_id=edge_id, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Q2.")

    from src.repositories import graph_ingest_runs_repo

    graph_ingest_runs_repo().create(
        corpus_ids=[CORPUS_A, CORPUS_B],
        caller="scheduler@system.local",
        documents_seen=3,
        claims_written=2,
        claims_rejected=[
            {"row": 0, "reason": "verbatim_gate_failed", "doc_id": "d1"},
            {"row": 1, "reason": "unresolved_doc_id", "doc_id": "d2"},
        ],
        deferred=[{"row": 2, "doc_id": "d3"}],
        subjects_created=2,
        subjects_deleted=0,
        review_items=[],
    )

    grp = user_groups_repo().create(name="sp-group", description="test", created_by="test-fixture")
    user_group_members_repo().add_member("admin1", grp["id"], source="test-fixture")
    resource_grants_repo().create(grp["id"], "collection", CORPUS_A, "test-fixture", "required")
    return subj


def _create_sharepoint_connection_named(conn_id: str, **config_overrides) -> str:
    from src.repositories import source_connections_repo

    config = {"tenant_id": "tenant-1", "client_id": "client-1"}
    config.update(config_overrides)
    source_connections_repo().create(
        id=conn_id, name=f"Corp SharePoint {conn_id}", source_type="sharepoint", config=config
    )
    return conn_id


def _create_sharepoint_connection(**config_overrides) -> str:
    return _create_sharepoint_connection_named("sp-conn-1", **config_overrides)


def test_pipeline_strip_counts_documents_extract_facts_edges(tmp_path, monkeypatch, pg_engine):
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=_TWO_SCOPES,
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    cells = _source_pipelines(user=_admin_user())[conn_id]
    fs = cells["file_source"]

    assert fs["crawl"]["documents"] == 3
    assert fs["extract"] == {"indexed": 1, "processing": 1, "needs_review": 1}
    # NOT computed here (perf follow-up, 2026-09-03) — see
    # `test_facts_graph_counts_endpoint_matches_the_old_page_numbers` below
    # for the same fixture's facts/edges count, now served by the lazy
    # `GET .../facts-graph-counts` endpoint instead.
    assert fs["graph"] is None


def test_facts_graph_counts_endpoint_matches_the_old_page_numbers(tmp_path, monkeypatch, pg_engine):
    """`GET .../facts-graph-counts` (`app.api.admin_sharepoint.facts_graph_
    counts`) now serves the SAME {facts, edges} numbers the page's own
    pipeline strip used to compute inline — same fixture as the test above,
    minus the page-render call."""
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=_TWO_SCOPES,
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.api.admin_sharepoint import facts_graph_counts

    counts = facts_graph_counts(conn_id, _user=_admin_user())
    # Approximate (perf incident follow-up, 2026-09-03): a flat GROUP BY
    # over `claims`, not the row-visibility-filtered count — but with no
    # corrections in this fixture, the numbers agree exactly.
    assert counts == {"facts": 1, "edges": 1, "graph_counts_kind": "approximate"}


def test_facts_graph_counts_endpoint_is_zero_with_no_scopes(tmp_path, monkeypatch, pg_engine):
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection()

    from app.api.admin_sharepoint import facts_graph_counts

    assert facts_graph_counts(conn_id, _user=_admin_user()) == {
        "facts": 0,
        "edges": 0,
        "graph_counts_kind": "approximate",
    }


def test_facts_graph_counts_endpoint_404s_for_a_non_sharepoint_connection(tmp_path, monkeypatch, pg_engine):
    from fastapi import HTTPException

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    from src.repositories import source_connections_repo

    source_connections_repo().create(id="not-sp", name="Snowflake", source_type="snowflake", config={})

    from app.api.admin_sharepoint import facts_graph_counts

    import pytest

    with pytest.raises(HTTPException) as exc:
        facts_graph_counts("not-sp", _user=_admin_user())
    assert exc.value.status_code == 404


def test_facts_graph_counts_endpoint_excludes_a_withheld_correction(tmp_path, monkeypatch, pg_engine):
    """The one thing `approximate_counts_for_collections` is honestly NOT
    the same as: a `wrong`/`restricted` correction still withholds a fact
    for every caller (a content-moderation concept, not RBAC) under the
    exact `count_visible_nodes_for_collections`, but the flat `GROUP BY`
    counts every claim regardless. Pinned so a future change to the
    correction semantics does not silently widen the gap without anyone
    noticing — the response is labeled `graph_counts_kind: "approximate"`
    precisely because of gaps like this one."""
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    fact_id = _fixture(pg_env)
    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=_TWO_SCOPES,
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from src.repositories.graph_pg import GraphPgRepository
    import src.db_pg as db_pg

    facts_repo_ = GraphPgRepository(db_pg.get_engine())
    # Withhold the fixture's one fact claim (CORPUS_A).
    facts_repo_.upsert_correction(
        subject_kind="fact",
        subject_id=fact_id,
        natural_keys={"aliases": []},
        verdict="wrong",
        reason="test",
        decided_by="admin1",
    )

    from app.api.admin_sharepoint import facts_graph_counts

    exact = facts_repo_.count_visible_nodes_for_collections(_admin_user(), [CORPUS_A, CORPUS_B])
    approx = facts_graph_counts(conn_id, _user=_admin_user())
    assert sum(exact.values()) == 0  # withheld -> zero, for every caller including admin
    assert approx["facts"] == 1  # the approximate count still sees the withheld claim
    assert approx["graph_counts_kind"] == "approximate"


def test_pipeline_strip_counts_documents_with_no_facts_ingest_run_at_all(tmp_path, monkeypatch, pg_engine):
    """The live symptom this fixes: a connection whose crawl indexed real
    files but never reached the (opt-in, off-by-default) facts stage used to
    report `crawl.documents == 0` / `extract == {}` forever — `scope_ids`
    came from `graph_ingest_runs_repo().distinct_corpus_ids()`, empty when no
    run had ever touched a collection. It now comes from the connection's
    OWN `config.scopes[].collection_id`, so the crawl/extract counts are
    correct whether or not facts extraction has ever run."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _seed_collection(CORPUS_A)
    _seed_corpus_file(CORPUS_A, "cf_a1", status="indexed")
    _seed_corpus_file(CORPUS_A, "cf_a2", status="indexed")
    _seed_corpus_file(CORPUS_A, "cf_a3", status="processing")
    # No `graph_ingest_runs_repo().create(...)` call anywhere in this test —
    # the old proxy would resolve `scope_ids == []` here.
    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=[{"source_scope_id": "s-a", "display_path": "A", "anonymize": False, "collection_id": CORPUS_A}],
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]

    assert fs["crawl"]["documents"] == 3
    assert fs["extract"] == {"indexed": 2, "processing": 1}
    assert fs["last_run"] is None  # honest: no ingest run has ever been recorded


def test_error_badges_from_the_last_run_report_are_categorized(tmp_path, monkeypatch, pg_engine):
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY", scopes=_TWO_SCOPES)
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    last_run = fs["last_run"]
    assert last_run is not None
    assert len(last_run["rejected_quotes"]) == 1
    assert last_run["rejected_quotes"][0]["reason"] == "verbatim_gate_failed"
    assert len(last_run["protocol_errors"]) == 1
    assert last_run["protocol_errors"][0]["reason"] == "unresolved_doc_id"
    assert len(last_run["deferred"]) == 1
    # O7 follow-up: no dropped source_url in this fixture's run — the badge
    # category is always present (never a missing key), just empty.
    assert last_run["source_urls_rejected"] == []

    # Cost placeholder is explicitly labeled as such and derived from the
    # same 3 queue items (1 rejected quote + 1 protocol error + 1 deferred)
    # — a dropped source_url is deliberately NOT in that count (the claim
    # itself still wrote, nothing is queued for retry over it).
    assert fs["queue"]["items"] > 0


def test_meaningfulness_floor_rejection_joins_the_rejected_quotes_badge(tmp_path, monkeypatch, pg_engine):
    """`quote_not_meaningful` (spec §8.4) is a DIFFERENT `claims_rejected`
    reason from `verbatim_gate_failed`, but the SAME gate (§8) doing its
    job — both must land in the `rejected_quotes` badge, never
    `protocol_errors` (unresolved doc id, malformed edge, …)."""
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY", scopes=_TWO_SCOPES)
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from src.repositories import graph_ingest_runs_repo

    graph_ingest_runs_repo().create(
        corpus_ids=[CORPUS_A],
        caller="scheduler@system.local",
        documents_seen=1,
        claims_written=0,
        claims_rejected=[
            {"row": 0, "reason": "quote_not_meaningful", "doc_id": "d5"},
            {"row": 1, "reason": "unresolved_doc_id", "doc_id": "d6"},
        ],
        deferred=[],
        subjects_created=0,
        subjects_deleted=0,
        review_items=[],
    )

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    last_run = fs["last_run"]
    rejected_reasons = {r["reason"] for r in last_run["rejected_quotes"]}
    assert rejected_reasons == {"quote_not_meaningful"}
    protocol_reasons = {r["reason"] for r in last_run["protocol_errors"]}
    assert "quote_not_meaningful" not in protocol_reasons
    assert "unresolved_doc_id" in protocol_reasons


def test_source_urls_rejected_badge_is_populated_from_the_last_run(tmp_path, monkeypatch, pg_engine):
    """O7 follow-up: a dropped `source_url` surfaces as its own badge
    category on the source card, itemized doc_id + reason — never folded
    into `protocol_errors` (a dropped source_url never rejects the claim,
    so it is a different signal)."""
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY", scopes=_TWO_SCOPES)
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from src.repositories import graph_ingest_runs_repo

    graph_ingest_runs_repo().create(
        corpus_ids=[CORPUS_A],
        caller="scheduler@system.local",
        documents_seen=1,
        claims_written=1,
        claims_rejected=[],
        deferred=[],
        subjects_created=0,
        subjects_deleted=0,
        review_items=[],
        source_urls_rejected=[{"doc_id": "d4", "reason": "not_https"}],
    )

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    rejected = fs["last_run"]["source_urls_rejected"]
    assert len(rejected) == 1
    assert rejected[0]["reason"] == "not_https"
    assert rejected[0]["doc_id"] == "d4"


def test_rejection_rows_resolve_doc_id_to_file_name_and_collection(tmp_path, monkeypatch, pg_engine):
    """The live-use complaint this fixes: a bare sha16 like
    `6a8e0bc93c07c56a` "tells nobody anything". `_enrich_sharepoint_
    rejection_rows` resolves it through `corpus_file_sources` to the corpus
    file's own name + its collection's name, added as a `doc` key alongside
    (never replacing) the raw `doc_id`/`reason` fields."""
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY", scopes=_TWO_SCOPES)
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from src.repositories import corpus_file_sources_repo

    # `d1` is the rejected-quote row's doc_id in `_fixture`'s last run —
    # anchor it to the already-seeded `cf_a1` (filename `cf_a1.md`) in
    # CORPUS_A ("col_a", named "col_a" — `_seed_collection` uses the id as
    # its display name too).
    corpus_file_sources_repo().upsert(
        corpus_file_id="cf_a1", corpus_id=CORPUS_A, source_stable_id="stable-1", source_doc_id="d1"
    )

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    rejected = fs["last_run"]["rejected_quotes"]
    assert len(rejected) == 1
    assert rejected[0]["doc_id"] == "d1"  # raw field untouched
    assert rejected[0]["reason"] == "verbatim_gate_failed"
    assert rejected[0]["doc"] == {"name": "cf_a1.md", "collection": CORPUS_A}


def test_rejection_rows_degrade_to_unresolved_when_doc_id_is_unknown(tmp_path, monkeypatch, pg_engine):
    """`_fixture`'s protocol-error doc_id (`d2`) was never anchored through
    `corpus_file_sources` — the card must fall back to `doc: None` (the
    template renders the raw sha16 + "not in any collection"), never a
    500 for the whole cell."""
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY", scopes=_TWO_SCOPES)
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    protocol_errors = fs["last_run"]["protocol_errors"]
    assert len(protocol_errors) == 1
    assert protocol_errors[0]["doc_id"] == "d2"
    assert protocol_errors[0]["doc"] is None


def test_identity_row_counts_matched_groups_and_ungranted_collections(tmp_path, monkeypatch, pg_engine):
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)
    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=_TWO_SCOPES,
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    # CORPUS_A is granted (1 group), CORPUS_B is not — fail-closed, counted.
    # `group_names` (source-card redesign §8) names the matched group(s) —
    # what the head's `Shared with` tile reads without a second fetch.
    assert fs["identity"] == {
        "groups_matched": 1,
        "collections_no_group": 1,
        "collections_total": 2,
        "group_names": ["sp-group"],
    }


def test_anonymization_distinguishes_requested_declared_and_pending(tmp_path, monkeypatch, pg_engine):
    """Spec §9.2/§13.2: the checkbox alone (`requested`) must never be
    read as `declared` — only the LATEST run's own declaration earns that.
    A_scope is requested AND the latest run declares it (-> declared);
    B_scope is requested but the run declares nothing for it (-> pending)."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _seed_collection(CORPUS_A)
    _seed_collection(CORPUS_B)

    from src.repositories import graph_ingest_runs_repo

    graph_ingest_runs_repo().create(
        corpus_ids=[CORPUS_A],
        caller="scheduler@system.local",
        documents_seen=1,
        claims_written=1,
        claims_rejected=[],
        deferred=[],
        subjects_created=1,
        subjects_deleted=0,
        review_items=[],
        anonymization={"declared": True, "scopes": {CORPUS_A: {"docs_anonymized": 2, "docs_skipped": 0}}},
    )

    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=[
            {"source_scope_id": "s-a", "display_path": "A", "anonymize": True, "collection_id": CORPUS_A},
            {"source_scope_id": "s-b", "display_path": "B", "anonymize": True, "collection_id": CORPUS_B},
        ],
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    assert fs["anonymization"] == {
        "requested": [CORPUS_A, CORPUS_B],
        "declared": [CORPUS_A],
        "pending": [CORPUS_B],
    }


def test_scopes_cell_lists_each_confirmed_scope_with_its_resolved_collection_and_group_state(
    tmp_path, monkeypatch, pg_engine
):
    """`scopes` is the connection's own `config.scopes`, reused through
    `admin_sharepoint._scope_out` — the exact shape the connect wizard's own
    step-3 "Share" preview reads, so clicking a scope row on the card can
    open the wizard straight onto that same row.

    NOT server-rendered into the page any more (perf follow-up,
    2026-09-03, second finding) — `_sharepoint_pipeline_cell` keeps only
    the cheap `scopes_total` count; the enriched rows this test pins are
    now served exclusively by `GET .../scopes`
    (`admin_sharepoint.list_scopes`), fetched by the card on expand.
    """
    import asyncio

    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)

    conn_id = _create_sharepoint_connection(
        cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY",
        scopes=[
            {"source_scope_id": "s-a", "display_path": "A / Contracts", "anonymize": False, "collection_id": CORPUS_A},
            {"source_scope_id": "s-b", "display_path": "B / Reports", "anonymize": False, "collection_id": CORPUS_B},
        ],
    )
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    assert fs["scopes_total"] == 2

    from app.api.admin_sharepoint import list_scopes

    body = asyncio.run(list_scopes(conn_id, user=_admin_user()))
    by_id = {s["source_scope_id"]: s for s in body["items"]}
    assert set(by_id) == {"s-a", "s-b"}
    # CORPUS_A is granted a group in `_fixture` -> no warning, group present.
    assert by_id["s-a"]["collection"]["name"] == CORPUS_A
    assert by_id["s-a"]["no_group_warning"] is False
    assert by_id["s-a"]["group_ids"]
    # CORPUS_B is left ungranted in `_fixture` -> the warning fires.
    assert by_id["s-b"]["collection"]["name"] == CORPUS_B
    assert by_id["s-b"]["no_group_warning"] is True
    assert by_id["s-b"]["group_ids"] == []


def test_anonymization_empty_when_no_scope_requests_it(tmp_path, monkeypatch, pg_engine):
    pg_env = pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _fixture(pg_env)  # last run exists but no `anonymization` block was sent
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY")
    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----")

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    assert fs["anonymization"] == {"requested": [], "declared": [], "pending": []}


def test_certificate_row_shows_origin_and_never_the_value(tmp_path, monkeypatch, pg_engine):
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(cert_private_key_env="SHAREPOINT_CERT_PRIVATE_KEY")
    monkeypatch.setenv(
        "SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nsecret-value\n-----END PRIVATE KEY-----"
    )

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    cert = fs["certificate"]
    assert cert["origin"] == "env"
    assert cert["env_name"] == "SHAREPOINT_CERT_PRIVATE_KEY"
    assert cert["error"] is None
    assert "secret-value" not in str(cert)


def test_no_sharepoint_connection_renders_no_file_source_cell(tmp_path, monkeypatch, pg_engine):
    pg_env_setup(tmp_path, monkeypatch, pg_engine)

    from app.web.router import _source_pipelines

    cells = _source_pipelines(user=_admin_user())
    for row in cells.values():
        assert "file_source" not in row


# ---------------------------------------------------------------------------
# Perf regression: /admin/data-sources page (bounded queries, bounded payload)
#
# A real SharePoint connection can carry 50-180 confirmed scopes; the page
# renders every SharePoint connection's pipeline strip in one server-side
# fold (`_source_inventory`). Before this fix, both the query count AND the
# inlined JSON payload scaled with total scope count across every
# connection on the page — see CHANGELOG / PR description for the
# before/after numbers.
# ---------------------------------------------------------------------------


def _many_scopes(n: int, *, prefix: str = "col") -> list[dict]:
    """Synthetic confirmed-scope config rows — no backing `file_corpora`/
    `corpus_files` rows needed: every code path under test degrades a
    missing collection to `None`/absent rather than raising, so this stays
    cheap to seed even at n=180."""
    return [
        {"source_scope_id": f"s-{prefix}-{i}", "display_path": f"/{prefix}/{i}", "collection_id": f"{prefix}_{i}"}
        for i in range(n)
    ]


def test_scopes_total_is_exact_and_not_capped(tmp_path, monkeypatch, pg_engine):
    """`cell["scopes"]` (the enriched, per-scope row list) is gone entirely
    from the page fold (perf follow-up, 2026-09-03, second finding) — the
    card fetches it lazily, unbounded, from `GET .../scopes` instead. Only
    the cheap `scopes_total` count survives here, and it is exact at any
    scope count — nothing to cap when nothing is inlined."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_many_scopes(60))

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    assert "scopes" not in fs
    assert "scopes_truncated" not in fs
    assert fs["scopes_total"] == 60


def test_scopes_total_is_exact_for_a_small_connection(tmp_path, monkeypatch, pg_engine):
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_many_scopes(3))

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    assert fs["scopes_total"] == 3


def test_source_pipelines_payload_size_does_not_scale_with_scope_count(tmp_path, monkeypatch, pg_engine):
    """The bug this guards: `cell["scopes"]` used to carry EVERY confirmed
    scope (path, collection, badges) for EVERY SharePoint connection on the
    page — the exact structure `{{ source_pipelines | tojson }}` inlines
    into the HTML response verbatim. A connection with 180 scopes made that
    inline payload roughly proportional to 180. `cell["scopes"]` is gone
    entirely now (perf follow-up, 2026-09-03, second finding — the enriched
    rows are fetched lazily instead, `GET .../scopes`), so the payload
    should not grow AT ALL between 60 and 180 scopes beyond the (tiny)
    `scopes_total` integer."""
    import json

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_many_scopes(60))

    from app.web.router import _source_pipelines

    small = _source_pipelines(user=_admin_user())
    small_bytes = len(json.dumps(small))

    from src.repositories import source_connections_repo

    source_connections_repo().update(conn_id, config={"tenant_id": "tenant-1", "scopes": _many_scopes(180)})
    large = _source_pipelines(user=_admin_user())
    large_bytes = len(json.dumps(large))

    # 60 -> 180 scopes is a 3x growth in the underlying config; the payload
    # should differ only by the (tiny) `scopes_total` integer, never by
    # anything proportional to scope count.
    assert large_bytes < small_bytes * 1.05, (
        f"source_pipelines payload grew {small_bytes} -> {large_bytes} bytes for a 3x scope-count "
        f"increase — scope rows must never be inlined again"
    )


def test_source_inventory_query_count_is_bounded_at_high_scope_count(tmp_path, monkeypatch, pg_engine):
    """Before the first perf fix: `_sharepoint_pipeline_cell` issued one
    `corpus_files.list_for_corpus` call PER SCOPE, one full-table
    `resource_grants` scan PER SCOPE (via `_scope_out` -> `_group_ids_for_
    collection`), and a `file_corpora.get` PER SCOPE — a 180-scope
    connection cost roughly 540 round trips on those three alone.

    Before the follow-up fix (perf follow-up, 2026-09-03, two more live
    findings on the same instance): `graph_repo().count_visible_facts_for_
    collections`/`count_visible_edges_for_collections` — the caller-scoped
    fact/edge counts feeding `cell["graph"]` — ran one query per corpus_id
    (~2 per scope, ~360 for 180 scopes), which is what a live instance's
    `pg_stat_activity` showed dominating the page's own render time (22 of
    ~28 samples over one page load were exactly these two statements); and
    `_scope_out` (the enriched per-scope rows for `cell["scopes"]`, capped
    at 50 in the FIRST fix) still cost a `file_corpora.get` per scope shown.
    Neither is computed at page-render time at all any more — `cell["graph"]`
    moved to the lazy `GET .../facts-graph-counts` endpoint, and
    `cell["scopes"]` is gone entirely in favor of `GET .../scopes`, both
    fetched by the card only once painted — so this connection's
    contribution to the page's query count is now flat regardless of scope
    count, independent of the 50-scope cap that used to bound it.
    """
    import sqlalchemy as sa

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    _create_sharepoint_connection(scopes=_many_scopes(180))

    import src.db_pg as db_pg
    from app.web.router import _source_pipelines

    statements: list = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db_pg.get_engine()
    sa.event.listen(engine, "before_cursor_execute", _capture)
    try:
        _source_pipelines(user=_admin_user())
    finally:
        sa.event.remove(engine, "before_cursor_execute", _capture)

    assert len(statements) < 30, (
        f"_source_pipelines issued {len(statements)} statements for a single 180-scope connection "
        f"— expected a small, scope-count-independent number now that facts/edges counts and scope "
        f"rows are both lazy"
    )
    assert not any("claims" in s for s in statements), (
        "_source_pipelines touched the `claims` table — the page render must never scan it; "
        "fact/edge counts are computed lazily by GET .../facts-graph-counts instead"
    )


def test_admin_data_sources_page_route_issues_no_claims_statements(tmp_path, monkeypatch, pg_engine):
    """The literal live regression: `GET /admin/data-sources`, driven through
    a real `TestClient` (not just the inner `_source_pipelines()` function),
    must never touch `claims` — the table the fact/edge visibility CTEs scan
    — regardless of how many SharePoint connections or scopes exist. Eight
    connections x 50 scopes each is the shape of the live instance that
    surfaced this."""
    import sqlalchemy as sa
    from fastapi.testclient import TestClient

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    for i in range(8):
        _create_sharepoint_connection_named(f"sp-conn-many-{i}", scopes=_many_scopes(50, prefix=f"c{i}"))

    import src.db_pg as db_pg
    from app.main import create_app

    app = create_app()
    client = TestClient(app)
    from app.auth.jwt import create_access_token

    token = create_access_token("admin1", "admin1@test.com")
    client.cookies.set("access_token", token)

    statements: list = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db_pg.get_engine()
    sa.event.listen(engine, "before_cursor_execute", _capture)
    try:
        resp = client.get("/admin/data-sources", headers={"Accept": "text/html"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", _capture)

    assert resp.status_code == 200, resp.text
    claims_statements = [s for s in statements if "claims" in s]
    assert not claims_statements, (
        f"GET /admin/data-sources issued {len(claims_statements)} statement(s) touching `claims` "
        f"across 8 connections x 50 scopes — the page route must issue ZERO: {claims_statements[:3]!r}"
    )


def test_admin_data_sources_page_response_size_is_bounded(tmp_path, monkeypatch, pg_engine):
    """The other half of the same live regression: the raw HTML response for
    `GET /admin/data-sources` must stay small regardless of scope count.

    Before this fix (measured on the deployed merge commit of the FIRST
    perf PR, already carrying the 50-scope cap): 8 connections x 50 scopes
    rendered ~343 KB — ~171 KB of it the inlined `SOURCE_PIPELINES` JSON's
    per-scope enriched rows (path, collection, group grants), which nothing
    on first paint reads (`app.web.router._sharepoint_pipeline_cell` only
    keeps the cheap `scopes_total` count now; the enriched list is fetched
    lazily by the card on expand, `GET .../scopes`). Target (coordinator,
    2026-09-03): well under 200 KB.
    """
    from fastapi.testclient import TestClient

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    for i in range(8):
        _create_sharepoint_connection_named(f"sp-conn-many-{i}", scopes=_many_scopes(50, prefix=f"c{i}"))

    from app.main import create_app
    from app.auth.jwt import create_access_token

    app = create_app()
    client = TestClient(app)
    token = create_access_token("admin1", "admin1@test.com")
    client.cookies.set("access_token", token)

    resp = client.get("/admin/data-sources", headers={"Accept": "text/html"})
    assert resp.status_code == 200, resp.text
    size = len(resp.content)
    assert size < 200_000, (
        f"GET /admin/data-sources returned {size} bytes for 8 connections x 50 scopes — "
        f"expected well under 200 000 (200 KB)"
    )
    # The enriched per-scope rows (path, collection badges) must not be
    # baked into the response at all — only fetched on expand. A specific
    # scope's own `display_path` (`_many_scopes`: `/c0/0`, `/c0/1`, …) is a
    # precise negative — `.ds-sp-scope-row__path` alone would also match
    # the (legitimate, static) CSS rule that styles it once fetched.
    assert "no collection yet" not in resp.text
    assert "/c0/0" not in resp.text
    assert "/c3/25" not in resp.text


def test_approximate_counts_for_collections_is_fast_at_200_collections(tmp_path, monkeypatch, pg_engine):
    """The literal fix for the production incident (2026-09-03): the exact
    per-caller visibility CTE ran 250-316s for a SINGLE connection's scopes
    on a live instance with ~390 collections. `approximate_counts_for_
    collections` — a flat, indexed `GROUP BY` over `claims`, no per-caller
    CTE — must stay well under a second even at 200 QUERIED collections x
    500 claims each (100 000 claims), with another 200 collections'
    worth (100 000 more claims, 200 000 total) as background data the
    query does NOT touch — a live instance's `claims` holds every
    connection's collections, not just the one being asked about, so a
    dataset where the WHERE clause matches 100% of the table (every row
    ever inserted) tests something artificially easier than production.
    Whether Postgres picks a sequential scan or an index scan
    (`idx_claims_corpus_id`, or the composite `idx_claims_corpus_audience`
    which also leads with `corpus_id`) is a cost-based call that depends on
    selectivity — see the comment above the EXPLAIN below for measurements
    at both ends. Either is fine; the timing assertion is what matters."""
    import time

    import sqlalchemy as sa

    pg_env_setup(tmp_path, monkeypatch, pg_engine)

    import src.db_pg as db_pg

    engine = db_pg.get_engine()
    n_collections = 200
    claims_per_collection = 500
    n_facts = 2000
    with engine.begin() as conn:
        # 400 collections total — 200 queried, 200 background noise.
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) "
                "SELECT 'col_' || i, 'col-' || i, 'Col ' || i, 'test' "
                "FROM generate_series(0, :n_minus_1) AS i"
            ),
            {"n_minus_1": 2 * n_collections - 1},
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                "SELECT 'cf_' || i, 'col_' || i, 'f' || i || '.md', 'sha_' || i, 'indexed' "
                "FROM generate_series(0, :n_minus_1) AS i"
            ),
            {"n_minus_1": 2 * n_collections - 1},
        )
        conn.execute(
            sa.text(
                "INSERT INTO nodes (id, type) SELECT 'fact_' || i, 'engagement' "
                "FROM generate_series(0, :n_minus_1) AS i"
            ),
            {"n_minus_1": n_facts - 1},
        )
        conn.execute(
            sa.text(
                "INSERT INTO edges (id, src, type, dst) "
                "SELECT 'edge_' || i, 'fact_' || i, 'related_to', 'fact_' || ((i + 1) % :n_facts) "
                "FROM generate_series(0, :n_minus_1) AS i"
            ),
            {"n_minus_1": n_facts - 1, "n_facts": n_facts},
        )
        # 400 collections x 500 claims = 200 000 rows; only the first 200
        # collections are ever passed to the method under test below.
        conn.execute(
            sa.text(
                """
                INSERT INTO claims (id, fact_id, edge_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash)
                SELECT
                    'claim_' || col || '_' || n,
                    CASE WHEN n % 2 = 0 THEN 'fact_' || ((col * :per_col + n) % :n_facts) ELSE NULL END,
                    CASE WHEN n % 2 = 1 THEN 'edge_' || ((col * :per_col + n) % :n_facts) ELSE NULL END,
                    'cf_' || col,
                    'col_' || col,
                    'sha_' || col,
                    'quote text',
                    'qh_' || col || '_' || n
                FROM generate_series(0, :n_col_minus_1) AS col, generate_series(0, :per_col_minus_1) AS n
                """
            ),
            {
                "per_col": claims_per_collection,
                "n_facts": n_facts,
                "n_col_minus_1": 2 * n_collections - 1,
                "per_col_minus_1": claims_per_collection - 1,
            },
        )
        conn.execute(sa.text("ANALYZE claims"))

    from src.repositories.graph_pg import GraphPgRepository

    repo = GraphPgRepository(engine)
    queried_ids = [f"col_{i}" for i in range(n_collections)]  # the other 200 are background noise

    # EXPLAIN first — captured for the record, not asserted on the specific
    # node type: at 50% selectivity (200 of 400 collections queried) the
    # planner correctly prefers ONE sequential pass over the matching
    # table (cost-based — a seq scan beats ~100 000 individual index
    # probes here) over an index scan; a real connection's own scope
    # count relative to the instance's total collections decides which
    # one it gets, and either is fine — the timing assertion below is
    # what actually matters. See the PR body for both EXPLAIN outputs
    # (this 50%-selectivity one and a low-selectivity one that DOES pick
    # `idx_claims_corpus_audience`, the composite index that also leads
    # with `corpus_id`).
    explain_sql = (
        "EXPLAIN SELECT corpus_id, COUNT(DISTINCT fact_id) AS facts, COUNT(DISTINCT edge_id) AS edges "
        "FROM claims WHERE corpus_id = ANY(:ids) GROUP BY corpus_id"
    )
    with engine.connect() as conn:
        plan_lines = [r[0] for r in conn.execute(sa.text(explain_sql), {"ids": queried_ids}).all()]
    plan_text = "\n".join(plan_lines)
    assert "claims" in plan_text  # sanity: the plan is actually over this table

    t0 = time.monotonic()
    counts = repo.approximate_counts_for_collections(queried_ids)
    elapsed = time.monotonic() - t0

    assert elapsed < 1.0, (
        f"approximate_counts_for_collections took {elapsed:.3f}s for {n_collections} of "
        f"{2 * n_collections} total collections ({claims_per_collection} claims each) — expected well under 1s"
    )
    assert len(counts) == n_collections
    # 250 fact claims + 250 edge claims per collection (n % 2 split).
    assert counts["col_0"] == {"facts": 250, "edges": 250}
    assert counts["col_199"] == {"facts": 250, "edges": 250}
    assert sum(c["facts"] for c in counts.values()) == n_collections * 250
    assert sum(c["edges"] for c in counts.values()) == n_collections * 250
    # The background noise (col_200..col_399) must never leak in.
    assert "col_200" not in counts


# ---------------------------------------------------------------------------
# Issue #2595 — "Never run" on a connection with a finished crawl behind it.
#
# Reported against an instance with 292 279 files indexed and an 805 143-fact
# graph built out of them: `/admin/data-sources` read "Never run", with no
# last run and no next run, while the Keboola connection beside it correctly
# read "Healthy · ✓ 6 min ago".
#
# Two independent causes, both pinned here:
#
#   1. The card's only healthy rung (`_spStateChip`, data_sources_page.js)
#      required `last_completed` AND `next_run_at`. `next_run_at` is `null`
#      whenever the instance-wide sweep (`extraction.schedule`, shipped
#      EMPTY — config/instance.yaml.example) is unconfigured or this
#      connection's own cadence is `off`, which made the rung unreachable on
#      a stock instance. The JS ladder itself is pinned in
#      `tests/test_admin_data_sources_page.py`; what is pinned HERE is the
#      server-side half of the same story — that `…/extraction/status` really
#      does answer `last_completed` + `next_run_at: None` together for the
#      reported configuration, so the ladder is what was wrong and not the
#      data underneath it.
#
#   2. The card carried no server-rendered run state at all. `last_crawl`
#      (`_sharepoint_pipeline_cell`) is the fix: the newest top-level
#      `extraction_runs` row, batched across the page.
# ---------------------------------------------------------------------------


def _finished_crawl(connection_id: str, *, files_done: int = 292_279, status: str = "done") -> str:
    """One complete top-level crawl on this connection, through the repo's
    own `start`/`finish` — never a hand-written INSERT, so this fixture can
    never drift from what the crawler actually records."""
    from src.repositories import extraction_runs_repo

    repo = extraction_runs_repo()
    run_id = repo.start(connection_id=connection_id, job_id="job-1")
    repo.finish(run_id, status=status, files_seen=files_done, files_done=files_done, report={"ok": True})
    return run_id


def test_source_card_carries_the_last_crawl_of_a_finished_connection(tmp_path, monkeypatch, pg_engine):
    """#2595 acceptance: a connection with a completed crawl shows its last
    checkpoint on the source card — server-rendered, with no poll involved."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)
    run_id = _finished_crawl(conn_id)

    from app.web.router import _source_pipelines

    fs = _source_pipelines(user=_admin_user())[conn_id]["file_source"]
    last_crawl = fs["last_crawl"]
    assert last_crawl is not None, "a connection with a finished crawl must not render as never run"
    assert last_crawl["id"] == run_id
    assert last_crawl["status"] == "done"
    assert last_crawl["files_done"] == 292_279
    # The checkpoint the card prints — an ISO string, ready for `tojson`.
    assert isinstance(last_crawl["finished_at"], str) and last_crawl["finished_at"]
    assert isinstance(last_crawl["started_at"], str) and last_crawl["started_at"]


def test_source_card_last_crawl_is_none_when_the_connection_never_ran(tmp_path, monkeypatch, pg_engine):
    """The other half of the same claim: "never run" must still be sayable,
    and must mean it. A fix that makes every card look healthy is not a fix."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)

    from app.web.router import _source_pipelines

    assert _source_pipelines(user=_admin_user())[conn_id]["file_source"]["last_crawl"] is None


def test_source_card_last_crawl_reports_a_live_run_as_running(tmp_path, monkeypatch, pg_engine):
    """A run still open reports `running` with no `finished_at` — the head
    tile says "running now" rather than inventing a finish time."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)

    from src.repositories import extraction_runs_repo

    run_id = extraction_runs_repo().start(connection_id=conn_id, job_id="job-live")

    from app.web.router import _source_pipelines

    last_crawl = _source_pipelines(user=_admin_user())[conn_id]["file_source"]["last_crawl"]
    assert last_crawl["id"] == run_id
    assert last_crawl["status"] == "running"
    assert last_crawl["finished_at"] is None


def test_source_card_last_crawl_reports_a_failure_as_failed(tmp_path, monkeypatch, pg_engine):
    """A connection whose last run FAILED must not read "Up to date" — the
    chip's first-paint seed distinguishes the three outcomes, so the seed has
    to carry the status honestly."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)
    _finished_crawl(conn_id, files_done=3, status="failed")

    from app.web.router import _source_pipelines

    assert _source_pipelines(user=_admin_user())[conn_id]["file_source"]["last_crawl"]["status"] == "failed"


def test_source_card_last_crawl_is_the_newest_run_per_connection(tmp_path, monkeypatch, pg_engine):
    """Two connections, two crawls, one batched `DISTINCT ON` — each card
    gets its OWN newest run, never the fleet's."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_a = _create_sharepoint_connection_named("sp-conn-a", scopes=_TWO_SCOPES)
    conn_b = _create_sharepoint_connection_named("sp-conn-b", scopes=_TWO_SCOPES)
    _finished_crawl(conn_a, files_done=11)
    newest_a = _finished_crawl(conn_a, files_done=22)
    run_b = _finished_crawl(conn_b, files_done=33)

    from app.web.router import _source_pipelines

    cells = _source_pipelines(user=_admin_user())
    assert cells[conn_a]["file_source"]["last_crawl"]["id"] == newest_a
    assert cells[conn_a]["file_source"]["last_crawl"]["files_done"] == 22
    assert cells[conn_b]["file_source"]["last_crawl"]["id"] == run_b
    assert cells[conn_b]["file_source"]["last_crawl"]["files_done"] == 33


def test_source_card_last_crawl_ignores_shard_children(tmp_path, monkeypatch, pg_engine):
    """A sharded crawl's PARENT row is what "last run" means for a site — a
    shard child must never surface as the card's own last run (the same
    `parent_run_id IS NULL` contract `last_completed`/the history drawer
    already hold)."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)

    from src.repositories import extraction_runs_repo

    repo = extraction_runs_repo()
    parent = repo.start(connection_id=conn_id, job_id="job-sharded", shards_total=2)
    child = repo.start(connection_id=conn_id, parent_run_id=parent, shard_key="s1", shard_label="Site A")
    repo.finish(child, status="done", files_done=5)
    repo.finish(parent, status="done", files_done=5)

    from app.web.router import _source_pipelines

    assert _source_pipelines(user=_admin_user())[conn_id]["file_source"]["last_crawl"]["id"] == parent


def test_extraction_status_answers_last_completed_with_no_next_run(tmp_path, monkeypatch, pg_engine):
    """#2595's root cause, proved from the server side: on a stock instance
    (`extraction.schedule` empty — the shipped default) the status endpoint
    answers a real `last_completed` alongside `next_run_at: None`.

    That combination is exactly what the card's ladder used to render as
    "Never run", because its only healthy rung demanded both. The data was
    never wrong; the rung was."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    monkeypatch.delenv("SCHEDULER_EXTRACTION_SCHEDULE", raising=False)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)
    _finished_crawl(conn_id)

    from app.api.admin_extraction import extraction_status

    status = extraction_status(conn_id, _user=_admin_user())
    assert status["last_completed"] is not None
    assert status["last_completed"]["files_done"] == 292_279
    assert status["running"] is None
    assert status["next_run_at"] is None
    assert status["runs_total"] == 1


def test_last_crawl_costs_one_batched_query_for_the_whole_page(tmp_path, monkeypatch, pg_engine):
    """The page fold must not grow a per-connection round trip (this module's
    own history: a per-scope loop here once took the whole app down — see
    `_sharepoint_pipeline_cell`'s `graph` note). `list_latest_for_connections`
    is ONE indexed `DISTINCT ON` for every SharePoint card on the page."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    for n in range(4):
        cid = _create_sharepoint_connection_named(f"sp-conn-{n}", scopes=_TWO_SCOPES)
        _finished_crawl(cid, files_done=n + 1)

    from src.repositories.extraction_runs_pg import ExtractionRunsPgRepository

    calls: list[list[str]] = []
    original = ExtractionRunsPgRepository.list_latest_for_connections

    def _counting(self, connection_ids, **kwargs):
        calls.append(list(connection_ids))
        return original(self, connection_ids, **kwargs)

    monkeypatch.setattr(ExtractionRunsPgRepository, "list_latest_for_connections", _counting)

    from app.web.router import _source_pipelines

    cells = _source_pipelines(user=_admin_user())

    assert len(calls) == 1, f"expected ONE batched read for four connections, got {len(calls)}: {calls}"
    assert sorted(calls[0]) == [f"sp-conn-{n}" for n in range(4)]
    for n in range(4):
        assert cells[f"sp-conn-{n}"]["file_source"]["last_crawl"]["files_done"] == n + 1


def test_last_crawl_falls_back_to_a_scoped_read_for_an_isolated_call(tmp_path, monkeypatch, pg_engine):
    """A direct call (a unit test, any caller outside the page fold) that
    passes no precomputed map still gets the right answer, at the
    one-connection cost — same contract the cell's three other batched inputs
    already hold."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)
    run_id = _finished_crawl(conn_id, files_done=7)

    from app.web.router import _sharepoint_pipeline_cell
    from src.repositories import source_connections_repo

    conn = source_connections_repo().get(conn_id)
    cell = _sharepoint_pipeline_cell(conn, _admin_user())
    assert cell["last_crawl"]["id"] == run_id
    assert cell["last_crawl"]["files_done"] == 7


def test_last_crawl_degrades_to_none_when_the_repo_raises(tmp_path, monkeypatch, pg_engine):
    """A status cell degrades; it never 500s the page. Same posture as every
    other sub-block of this cell."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)
    _finished_crawl(conn_id)

    from src.repositories.extraction_runs_pg import ExtractionRunsPgRepository

    def _boom(self, connection_ids, **kwargs):
        raise RuntimeError("extraction_runs unavailable")

    monkeypatch.setattr(ExtractionRunsPgRepository, "list_latest_for_connections", _boom)

    from app.web.router import _source_pipelines

    cells = _source_pipelines(user=_admin_user())
    assert cells[conn_id]["file_source"]["last_crawl"] is None
    # …and the rest of the cell is still there.
    assert cells[conn_id]["file_source"]["crawl"]["documents"] == 0


def test_admin_data_sources_page_serves_the_last_crawl_to_the_card(tmp_path, monkeypatch, pg_engine):
    """#2595, end to end over HTTP, the way the report was made: `GET
    /admin/data-sources` as an admin, on a Postgres-backed instance whose
    SharePoint connection has one finished crawl and NO configured sweep.

    The reporter read this response's HTML directly and found "Never run".
    The response must now carry the run — inside the inlined
    `SOURCE_PIPELINES` the card's first paint reads — so the card is right
    before any poll, and the browser-side ladder (pinned in
    `tests/test_admin_data_sources_page.py::TestSharePointStateChipLadder`)
    has the data it needs to say so."""
    import json

    from fastapi.testclient import TestClient

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    monkeypatch.delenv("SCHEDULER_EXTRACTION_SCHEDULE", raising=False)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)
    run_id = _finished_crawl(conn_id)

    from app.auth.jwt import create_access_token
    from app.main import create_app

    client = TestClient(create_app())
    client.cookies.set("access_token", create_access_token("admin1", "admin1@test.com"))
    resp = client.get("/admin/data-sources", headers={"Accept": "text/html"})
    assert resp.status_code == 200, resp.text

    # `SOURCE_PIPELINES` is inlined as `{{ source_pipelines | tojson }}`; pull
    # the object back out and assert on the DATA, not on incidental
    # formatting of the surrounding HTML.
    marker = "let SOURCE_PIPELINES = "
    start = resp.text.index(marker) + len(marker)
    end = resp.text.index("\n", start)
    pipelines = json.loads(resp.text[start:end].rstrip(";"))

    last_crawl = pipelines[conn_id]["file_source"]["last_crawl"]
    assert last_crawl is not None, "the page must not serve a finished connection as never run"
    assert last_crawl["id"] == run_id
    assert last_crawl["status"] == "done"
    assert last_crawl["files_done"] == 292_279
    assert last_crawl["finished_at"]


def test_admin_data_sources_page_costs_one_extraction_runs_statement(tmp_path, monkeypatch, pg_engine):
    """The same bound the `claims` guard above holds, for the table #2595
    added to the page fold: eight connections must cost ONE statement
    against `extraction_runs`, never eight."""
    import sqlalchemy as sa
    from fastapi.testclient import TestClient

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    for i in range(8):
        cid = _create_sharepoint_connection_named(f"sp-conn-many-{i}", scopes=_TWO_SCOPES)
        _finished_crawl(cid, files_done=i + 1)

    import src.db_pg as db_pg
    from app.auth.jwt import create_access_token
    from app.main import create_app

    client = TestClient(create_app())
    client.cookies.set("access_token", create_access_token("admin1", "admin1@test.com"))

    statements: list = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db_pg.get_engine()
    sa.event.listen(engine, "before_cursor_execute", _capture)
    try:
        resp = client.get("/admin/data-sources", headers={"Accept": "text/html"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", _capture)

    assert resp.status_code == 200, resp.text
    run_statements = [s for s in statements if "extraction_runs" in s]
    assert len(run_statements) == 1, (
        f"GET /admin/data-sources issued {len(run_statements)} statement(s) against `extraction_runs` "
        f"for 8 connections — expected exactly 1 batched read: {run_statements[:3]!r}"
    )


# --- #2623 review: the server-rendered seed must not claim a dead crawl is live ---


def test_last_crawl_reports_a_quiet_running_row_as_stalled(tmp_path, monkeypatch, pg_engine):
    """A worker killed outright finalizes nothing, so a row can sit at
    `running` forever. The card's own poll is gated on
    `document.visibilityState`, so a background tab never reaches the endpoint
    that would derive `stalled` — the server-rendered seed has to do it, or
    the fix for #2595 buys back its own defect with the sign flipped.

    Cheap by construction: the checkpoint-age half of `_derived_outcome`,
    which needs no extra query at all (see `_crawl_liveness_status`)."""
    import sqlalchemy as sa

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)

    from src.repositories import extraction_runs_repo

    run_id = extraction_runs_repo().start(connection_id=conn_id, job_id="job-dead")
    # Drag the checkpoint back well past the stall threshold — the worker died
    # two hours ago and wrote nothing since.
    from src.db_pg import get_engine

    with get_engine().begin() as c:
        c.execute(
            sa.text("UPDATE extraction_runs SET checkpoint_at = now() - interval '2 hours' WHERE id = :id"),
            {"id": run_id},
        )

    from app.web.router import _source_pipelines

    last_crawl = _source_pipelines(user=_admin_user())[conn_id]["file_source"]["last_crawl"]
    assert last_crawl["status"] == "stalled", "a quiet `running` row must not render as live work"
    # The stored value is never rewritten — the DERIVATION is the reader's job,
    # and the row keeps saying what it actually says.
    assert last_crawl["stored_status"] == "running"


def test_last_crawl_still_reports_a_fresh_running_row_as_running(tmp_path, monkeypatch, pg_engine):
    """The other side of the same rule: a run that checkpointed a moment ago
    is live, and must keep saying so."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection(scopes=_TWO_SCOPES)

    from src.repositories import extraction_runs_repo

    extraction_runs_repo().start(connection_id=conn_id, job_id="job-live")

    from app.web.router import _source_pipelines

    last_crawl = _source_pipelines(user=_admin_user())[conn_id]["file_source"]["last_crawl"]
    assert last_crawl["status"] == "running"
    assert last_crawl["stored_status"] == "running"


def test_last_crawl_liveness_costs_no_extra_query_for_an_ended_run(tmp_path, monkeypatch, pg_engine):
    """`_crawl_liveness_status` returns immediately for any row that already
    ended, so the common case (every connection idle) pays nothing for the
    derivation — and it never reaches the `jobs` table on ANY path, which is
    what keeps the page fold at its one batched read."""
    import sqlalchemy as sa
    from fastapi.testclient import TestClient

    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    for i in range(4):
        cid = _create_sharepoint_connection_named(f"sp-conn-idle-{i}", scopes=_TWO_SCOPES)
        _finished_crawl(cid, files_done=i + 1)

    import src.db_pg as db_pg
    from app.auth.jwt import create_access_token
    from app.main import create_app

    client = TestClient(create_app())
    client.cookies.set("access_token", create_access_token("admin1", "admin1@test.com"))

    statements: list = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db_pg.get_engine()
    sa.event.listen(engine, "before_cursor_execute", _capture)
    try:
        resp = client.get("/admin/data-sources", headers={"Accept": "text/html"})
    finally:
        sa.event.remove(engine, "before_cursor_execute", _capture)

    assert resp.status_code == 200, resp.text
    assert len([s for s in statements if "extraction_runs" in s]) == 1
    job_statements = [s for s in statements if " jobs" in s or "FROM jobs" in s]
    assert not job_statements, (
        f"the liveness derivation must never reach the `jobs` table on the page fold: {job_statements[:3]!r}"
    )


def _ingest_run(corpus_ids: list[str], *, rejected: list[dict], age_minutes: int) -> str:
    """One persisted facts-ingest run report touching ``corpus_ids``, backdated
    ``age_minutes`` so the test controls which run is "newest"."""
    from src.db_pg import get_engine
    from src.repositories import graph_ingest_runs_repo

    run_id = graph_ingest_runs_repo().create(
        corpus_ids=corpus_ids,
        caller="scheduler@system.local",
        documents_seen=1,
        claims_written=0,
        claims_rejected=rejected,
        deferred=[],
        subjects_created=0,
        subjects_deleted=0,
        review_items=[],
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE graph_ingest_runs SET created_at = now() - make_interval(mins => :m) WHERE id = :id"),
            {"m": age_minutes, "id": run_id},
        )
    return run_id


def test_rejected_facts_last_pass_is_this_connections_own_newest_run(tmp_path, monkeypatch, pg_engine):
    """The "Rejected facts (last pass)" badges used to read the newest facts-ingest run on
    the WHOLE instance (`list_recent(limit=1)`), so a second connection's pass
    replaced this card's badges with its own. Each card now reads the newest
    run whose `corpus_ids` overlap its OWN scope collections."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_a = _create_sharepoint_connection_named(
        "sp-a", scopes=[{"source_scope_id": "s-a", "display_path": "A", "collection_id": CORPUS_A}]
    )
    conn_b = _create_sharepoint_connection_named(
        "sp-b", scopes=[{"source_scope_id": "s-b", "display_path": "B", "collection_id": CORPUS_B}]
    )
    conn_none = _create_sharepoint_connection_named(
        "sp-none", scopes=[{"source_scope_id": "s-c", "display_path": "C", "collection_id": "col_c"}]
    )
    run_a = _ingest_run(
        [CORPUS_A], rejected=[{"row": 0, "reason": "verbatim_gate_failed", "doc_id": "d1"}], age_minutes=30
    )
    _ingest_run([CORPUS_A], rejected=[], age_minutes=60)  # older run on A — never the "last pass"
    run_b = _ingest_run([CORPUS_B], rejected=[], age_minutes=1)  # the instance's newest run

    from app.web.router import _source_pipelines

    cells = _source_pipelines(user=_admin_user())
    last_a = cells[conn_a]["file_source"]["last_run"]
    assert last_a is not None and last_a["id"] == run_a
    assert len(last_a["rejected_quotes"]) == 1
    assert cells[conn_b]["file_source"]["last_run"]["id"] == run_b
    # A connection no facts pass ever touched says so, rather than borrowing
    # another connection's pass.
    assert cells[conn_none]["file_source"]["last_run"] is None
    assert cells[conn_none]["file_source"]["queue"]["items"] == 0


def test_rejected_facts_last_pass_fallback_is_scoped_too(tmp_path, monkeypatch, pg_engine):
    """A direct `_sharepoint_pipeline_cell` call (no precomputed map) scopes
    the same way as the batched page read."""
    pg_env_setup(tmp_path, monkeypatch, pg_engine)
    conn_id = _create_sharepoint_connection_named(
        "sp-a", scopes=[{"source_scope_id": "s-a", "display_path": "A", "collection_id": CORPUS_A}]
    )
    run_a = _ingest_run([CORPUS_A, CORPUS_B], rejected=[], age_minutes=30)
    _ingest_run([CORPUS_B], rejected=[], age_minutes=1)

    from app.web.router import _sharepoint_pipeline_cell
    from src.repositories import source_connections_repo

    cell = _sharepoint_pipeline_cell(source_connections_repo().get(conn_id), _admin_user())
    assert cell["last_run"]["id"] == run_a
