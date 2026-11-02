"""The Knowledge Graph quality report against a real Postgres graph, on a
seeded graph whose every number is known, driven through the script's own
command line so the read-only engine and the savepoints are the real ones."""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from scripts.facts_quality_report import main


def _ontology_document() -> dict:
    return {
        "semantic_model": [
            {
                "name": "invented",
                "datasets": [
                    {"name": "client", "source": "ontology_node_type:client", "description": "A paying customer."},
                    {"name": "sponsor", "source": "ontology_node_type:sponsor", "description": "An investor."},
                    {"name": "person", "source": "ontology_node_type:person"},
                ],
                "relationships": [{"name": "advises", "from": "client", "to": "sponsor"}],
            }
        ]
    }


def _seed_ontology(conn) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO semantic_models (id, slug, name, document, document_json, spec_version, content_hash) "
            "VALUES ('sm1', 'ontology', 'ontology', '', CAST(:doc AS JSONB), '1', 'h')"
        ),
        {"doc": json.dumps(_ontology_document())},
    )


def _node(conn, node_id: str, type_: str, natural_key: str) -> None:
    conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES (:id, :type)"), {"id": node_id, "type": type_})
    conn.execute(
        sa.text("INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:id, :type, :nk)"),
        {"id": node_id, "type": type_, "nk": natural_key},
    )


def _file(conn, file_id: str, path: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status, path) "
            "VALUES (:id, 'col_a', :id, :id, 'indexed', :path)"
        ),
        {"id": file_id, "path": path},
    )


def _claim(conn, claim_id: str, file_id: str, *, fact_id=None, edge_id=None, dated: bool = False) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO claims (id, fact_id, edge_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash, "
            "document_date) VALUES (:id, :fact, :edge, :file, 'col_a', :file, :quote, :id, :date)"
        ),
        {
            "id": claim_id,
            "fact": fact_id,
            "edge": edge_id,
            "file": file_id,
            "quote": f"quote for {claim_id}",
            "date": "2026-01-15" if dated else None,
        },
    )


def _seed_graph(engine) -> None:
    with engine.begin() as conn:
        _seed_ontology(conn)
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES ('col_a', 'col_a', 'col_a', 'u')")
        )
        _file(conn, "keep", "/deals/keep.md")
        _file(conn, "keep2", "/deals/keep2.md")
        _file(conn, "drop", "/deals/excluded/drop.md")
        _node(conn, "f1", "client", "client:acme-corp")
        _node(conn, "f2", "client", "client:acme-corporation")
        _node(conn, "f3", "sponsor", "sponsor:acme")
        _node(conn, "f4", "person", "person:nora-vantable")
        _node(conn, "f5", "widget", "widget:gizmo")
        _node(conn, "f6", "client", "sponsor:fabrikam")
        conn.execute(sa.text("INSERT INTO edges (id, src, dst, type) VALUES ('e1', 'f1', 'f3', 'advises')"))
        conn.execute(sa.text("INSERT INTO edges (id, src, dst, type) VALUES ('e2', 'f4', 'f5', 'rumored_with')"))
        conn.execute(
            sa.text("INSERT INTO edges (id, src, dst, type) VALUES ('e3', 'f1', 'f2', 'possible_duplicate_of')")
        )
        _claim(conn, "c1", "keep", fact_id="f1", dated=True)
        _claim(conn, "c2", "keep2", fact_id="f1")
        _claim(conn, "c3", "keep", fact_id="f2")
        _claim(conn, "c4", "drop", fact_id="f3")
        _claim(conn, "c5", "keep", fact_id="f4")
        _claim(conn, "c6", "keep", fact_id="f5")
        _claim(conn, "c7", "drop", edge_id="e1")
        _claim(conn, "c8", "keep", edge_id="e2")


@pytest.fixture
def graph(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    _seed_graph(pg_engine_at_head)
    return pg_engine_at_head


def _run(engine, tmp_path, *extra: str) -> dict:
    out = tmp_path / "report.json"
    code = main(["--dsn", engine.url.render_as_string(hide_password=False), "--json", str(out), *extra])
    assert code == 0
    return json.loads(out.read_text())


def test_layer_one_numbers_on_a_known_graph(graph, tmp_path):
    report = _run(graph, tmp_path, "--exclude-path", "*/excluded/*")
    assert set(report) == {"schema_version", "generated_at", "graph_fingerprint", "sections", "unavailable"}
    assert report["unavailable"] == []
    sections = report["sections"]

    counts = sections["counts"]
    assert (counts["nodes"], counts["edges"], counts["claims"]) == (6, 3, 8)
    assert counts["by_type"]["client"] == {"nodes": 3, "edges": 2, "claims": 3}

    off = sections["off_ontology"]
    assert off["off_ontology_nodes"] == 1
    assert off["by_type"] == {"widget": 1}
    assert off["off_ontology_edges"] == 1
    assert off["off_ontology_edge_share"] == 0.5
    assert off["system_edges_not_counted"] == 1

    dated = sections["dated_claims"]
    assert (dated["dated"], dated["claims"]) == (1, 8)

    duplicates = sections["duplicates"]
    assert duplicates["surplus"] == 1
    assert duplicates["by_type"]["client"]["clusters"] == 1

    same = sections["same_name_several_types"]
    assert same["names_under_several_types"] == 1
    assert same["type_pairs"] == [{"types": ["client", "sponsor"], "names": 1}]

    thin = sections["thin_evidence"]
    assert (thin["one_claim"], thin["one_file"], thin["no_evidence"]) == (1, 4, 1)

    assert sections["malformed_ids"]["nodes"] == 1
    assert sections["malformed_ids"]["by_type"] == {"client": {"nodes": 1, "aliases": 1}}

    excluded = sections["excluded_paths"]
    assert (excluded["files_excluded"], excluded["claims_excluded"]) == (1, 2)
    assert excluded["claims_excluded_share"] == 0.25
    assert excluded["nodes_evidenced_only_by_excluded"] == 1
    assert excluded["by_type"] == {"sponsor": 1}
    assert excluded["edges_evidenced_only_by_excluded"] == 1

    elsewhere = _run(graph, tmp_path, "--exclude-path", "*/excluded/*", "--exclude-collection", "col_other")
    assert elsewhere["sections"]["excluded_paths"]["claims_excluded"] == 0

    from scripts.facts_fragmentation_report import audit, read_only_engine

    engine = read_only_engine(graph.url.render_as_string(hide_password=False))
    with engine.connect() as conn:
        exact = audit(conn, tiers=["exact_core"], sample=0, max_block=500)
    assert exact["totals"]["redundant_facts"] == duplicates["surplus"]

    again = _run(graph, tmp_path)
    assert again["graph_fingerprint"] == report["graph_fingerprint"]


def test_excluded_paths_match_what_the_prune_actually_removes(graph, tmp_path):
    from connectors.sharepoint.facts_exclusions import sweep_orphans_chunk
    from src.repositories.graph_pg import GraphPgRepository

    sweep_orphans_chunk(limit=1000, grace_seconds=0)
    excluded = _run(graph, tmp_path, "--exclude-path", "*/EXCLUDED/*")["sections"]["excluded_paths"]
    with graph.connect() as conn:
        nodes_before = set(conn.execute(sa.text("SELECT id FROM nodes")).scalars())
        edges_before = set(conn.execute(sa.text("SELECT id FROM edges")).scalars())

    GraphPgRepository(graph).delete_claims_for_file("drop")
    sweep_orphans_chunk(limit=1000, grace_seconds=0)

    with graph.connect() as conn:
        nodes_after = set(conn.execute(sa.text("SELECT id FROM nodes")).scalars())
        edges_after = set(conn.execute(sa.text("SELECT id FROM edges")).scalars())
    assert nodes_before - nodes_after == {"f3"}
    assert excluded["nodes_evidenced_only_by_excluded"] == len(nodes_before - nodes_after)
    assert excluded["edges_evidenced_only_by_excluded"] == len(edges_before - edges_after)


def test_anchors_and_named_checks(graph, tmp_path):
    anchors = tmp_path / "anchors.yaml"
    anchors.write_text("client: [Acme Corporation, Ghost Ltd]\nsponsor: [Acme]\n")
    checks = tmp_path / "checks.yaml"
    checks.write_text(
        json.dumps(
            [
                {
                    "id": "clients",
                    "description": "d",
                    "sql": "SELECT count(*) FROM nodes WHERE type='client'",
                    "op": "==",
                    "value": 3,
                },
                {
                    "id": "literal",
                    "sql": "SELECT count(*) FROM node_aliases WHERE natural_key LIKE 'client:%';",
                    "op": ">=",
                    "value": 2,
                },
                {"id": "too-many", "sql": "SELECT count(*) FROM nodes", "op": "<", "value": 1},
                {"id": "bad-sql", "sql": "SELEC nope", "op": "==", "value": 1},
                {"id": "two-rows", "sql": "SELECT id FROM nodes", "op": "==", "value": 1},
                {
                    "id": "writes",
                    "sql": "WITH w AS (INSERT INTO nodes (id, type) VALUES ('x', 'y') RETURNING 1) SELECT * FROM w",
                    "op": "==",
                    "value": 1,
                },
                {"id": "stacked", "sql": "SELECT 1; DELETE FROM nodes", "op": "==", "value": 1},
                {"id": "after", "sql": "SELECT 7", "op": "==", "value": 7},
            ]
        )
    )
    report = _run(graph, tmp_path, "--anchors", str(anchors), "--checks", str(checks))

    client = report["sections"]["anchors"]["by_type"]["client"]
    assert (client["anchors"], client["anchors_covered"]) == (2, 1)
    assert client["nodes_per_covered_anchor_mean"] == 2
    assert client["nodes_per_covered_anchor_worst"] == 2
    assert client["unanchored_nodes"] == 1
    assert "uncovered_anchors" not in client
    assert report["sections"]["anchors"]["by_type"]["sponsor"]["anchors_covered"] == 1

    results = {row["id"]: row for row in report["sections"]["checks"]["results"]}
    assert results["clients"]["status"] == "pass"
    assert results["literal"]["value"] == 2
    assert results["too-many"]["status"] == "fail"
    assert results["too-many"]["value"] == 6
    assert results["bad-sql"]["status"] == "error"
    assert results["two-rows"]["error"] == "must_return_one_number"
    assert results["writes"]["status"] == "error"
    assert results["stacked"]["status"] == "error"
    assert results["after"]["status"] == "pass"
    with graph.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM nodes")).scalar() == 6


def test_the_connection_refuses_writes_and_older_schemas_report_unavailable(graph, tmp_path):
    from scripts.facts_fragmentation_report import read_only_engine

    engine = read_only_engine(graph.url.render_as_string(hide_password=False))
    with engine.connect() as conn, pytest.raises(sa.exc.DBAPIError, match="read-only"):
        conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES ('x', 'client')"))

    with graph.begin() as conn:
        conn.execute(sa.text("ALTER TABLE corpus_file_sources DROP COLUMN source_modified_at"))
    report = _run(graph, tmp_path)
    assert report["sections"]["dated_claims"]["source_dates"] is None
    assert report["sections"]["dated_claims"]["dated"] == 1
    assert report["unavailable"] == [
        {
            "section": "dated_claims",
            "reason": "missing_column:corpus_file_sources.source_modified_at",
            "metric": "source_dates",
        }
    ]


def test_a_timed_out_section_is_unavailable_and_the_rest_still_runs(graph, tmp_path, monkeypatch):
    import scripts.facts_quality_report as module

    def too_slow(conn):
        conn.execute(sa.text("SELECT pg_sleep(3)"))
        return {}

    monkeypatch.setattr(module, "_thin_evidence", too_slow)
    report = _run(graph, tmp_path, "--statement-timeout", "1")
    assert report["sections"]["thin_evidence"] is None
    assert {"section": "thin_evidence", "reason": "statement_timeout"} in report["unavailable"]
    assert report["sections"]["malformed_ids"]["nodes"] == 1


def test_a_missing_ontology_is_reported_not_counted_as_zero(graph, tmp_path):
    with graph.begin() as conn:
        conn.execute(sa.text("DELETE FROM semantic_models"))
    report = _run(graph, tmp_path, "--redact")
    assert report["sections"]["off_ontology"] is None
    assert {"section": "off_ontology", "reason": "ontology_not_loaded:no_ontology_model"} in report["unavailable"]
    assert "client" not in json.dumps(report["sections"]["counts"]["by_type"])


@pytest.mark.parametrize("extra", [(), ("--redact", "--show-failures")])
def test_shareable_json_holds_no_entity_names(graph, tmp_path, extra):
    anchors = tmp_path / "anchors.yaml"
    anchors.write_text("client: [Ghost Ltd]\n")
    raw = json.dumps(_run(graph, tmp_path, "--anchors", str(anchors), *extra))
    for name in ("acme", "fabrikam", "gizmo", "nora", "ghost"):
        assert name not in raw.lower()
    if extra:
        assert "widget" not in raw
        assert "client" in raw


def test_the_sample_is_seeded_and_skips_off_ontology_types(graph):
    from scripts.facts_fragmentation_report import read_only_engine
    from scripts.facts_quality_report import Options, Report, _columns, _load_ontology, _prepare_judge

    engine = read_only_engine(graph.url.render_as_string(hide_password=False))
    options = Options(sample_size=4, seed=3, judge=True)
    drawn = []
    for _ in range(2):
        with engine.connect() as conn:
            report = Report(options)
            report.columns = _columns(conn)
            _load_ontology(conn, report)
            drawn.append(_prepare_judge(conn, report, options))
    assert [c.claim_id for c in drawn[0]["claims"]] == [c.claim_id for c in drawn[1]["claims"]]
    assert {c.type for c in drawn[0]["claims"]} == {"client", "sponsor", "person"}
    assert drawn[0]["skipped_off_ontology_claims"] == 1
    assert all(c.natural_key and c.quote for c in drawn[0]["claims"])
