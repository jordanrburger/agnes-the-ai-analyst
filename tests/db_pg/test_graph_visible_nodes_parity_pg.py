from __future__ import annotations

import random

import pytest
import sqlalchemy as sa

import src.sharepoint_access.scope as scope_module
from src.sharepoint_access.scope import Sql, merge_params
from tests.helpers.read_scope import collection_scope

COLLECTIONS = [f"col{i}" for i in range(6)]


def _reference_visible_cte(scope, corpus_id: str | None = None) -> Sql:
    own_vis = scope.fact_claim_visible("c2", "cand.subject_id")
    vis3 = scope.claim_visible("c3")
    vis_ec = scope.claim_visible("ec")
    revealed_visible = scope.revealed_with_evidence(
        "cand.subject_id IN (SELECT subject_id FROM revealed_ids)", "rv.fact_id = cand.subject_id"
    )
    all_ev_sql = "TRUE" if scope.all_evidence else "FALSE"
    return Sql(
        f"""
        candidates AS (
            SELECT DISTINCT m.fact_id AS subject_id FROM node_collection_membership m
            WHERE {"TRUE" if corpus_id is None else "m.corpus_id = :corpus_id"} AND NOT EXISTS (
                SELECT 1 FROM corrections co
                WHERE co.subject_kind = 'fact' AND co.subject_id = m.fact_id
                  AND co.verdict IN ('wrong', 'restricted')
            )
        ),
        revealed_ids AS (
            SELECT subject_id FROM corrections WHERE subject_kind = 'fact' AND verdict = 'revealed'
        ),
        endpoint_claims AS (
            SELECT DISTINCT cand.subject_id AS subject_id, c.corpus_id AS corpus_id, c.audience AS audience,
                   c.corpus_file_id AS corpus_file_id
            FROM candidates cand
            JOIN edges e ON (e.src = cand.subject_id OR e.dst = cand.subject_id)
            JOIN claims c ON c.edge_id = e.id
            WHERE NOT EXISTS (
                SELECT 1 FROM corrections co
                WHERE co.subject_kind = 'edge' AND co.subject_id = e.id
                  AND co.verdict IN ('wrong', 'restricted')
            )
        ),
        visible AS (
            SELECT cand.subject_id,
                   (cand.subject_id IN (SELECT subject_id FROM revealed_ids)) AS is_revealed
            FROM candidates cand
            WHERE {revealed_visible}
               OR (
                    NOT {all_ev_sql}
                    AND (
                        {own_vis}
                        OR EXISTS (SELECT 1 FROM endpoint_claims ec WHERE ec.subject_id = cand.subject_id AND {vis_ec})
                    )
               )
               OR (
                    {all_ev_sql}
                    AND (
                        EXISTS (SELECT 1 FROM claims c2 WHERE c2.fact_id = cand.subject_id)
                        OR EXISTS (SELECT 1 FROM endpoint_claims ec WHERE ec.subject_id = cand.subject_id)
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM claims c3
                        WHERE c3.fact_id = cand.subject_id AND NOT ({vis3})
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM endpoint_claims ec WHERE ec.subject_id = cand.subject_id AND NOT ({vis_ec})
                    )
               )
        )
        """,
        merge_params(own_vis, vis3, vis_ec),
    )


def _seed_graph(engine) -> None:
    rng = random.Random(20261023)
    files = [(f"f{i}", COLLECTIONS[i % len(COLLECTIONS)]) for i in range(12)]
    nodes = [f"n{i}" for i in range(150)]
    edges = {}
    while len(edges) < 300:
        src, dst = rng.choice(nodes), rng.choice(nodes)
        edges.setdefault((src, dst), f"e{len(edges)}")
    claims = []
    for i in range(250):
        file_id, corpus_id = rng.choice(files)
        audience = "execs" if corpus_id == "col4" and rng.random() < 0.5 else None
        claims.append(
            {
                "id": f"cf{i}",
                "fact_id": rng.choice(nodes[:110]),
                "edge_id": None,
                "file": file_id,
                "corpus": corpus_id,
                "aud": audience,
            }
        )
    edge_ids = list(edges.values())
    for i in range(250):
        file_id, corpus_id = rng.choice(files)
        audience = "execs" if corpus_id == "col4" and rng.random() < 0.5 else None
        claims.append(
            {
                "id": f"ce{i}",
                "fact_id": None,
                "edge_id": rng.choice(edge_ids),
                "file": file_id,
                "corpus": corpus_id,
                "aud": audience,
            }
        )
    nodes += ["n_endpoint_ok", "n_endpoint_withheld", "n_anchor"]
    edges[("n_endpoint_ok", "n_anchor")] = "e_ok"
    edges[("n_endpoint_withheld", "n_anchor")] = "e_withheld"
    for fact in ("n_endpoint_ok", "n_endpoint_withheld", "n_anchor"):
        claims.append(
            {"id": f"c_{fact}", "fact_id": fact, "edge_id": None, "file": "f5", "corpus": "col5", "aud": None}
        )
    for edge in ("e_ok", "e_withheld"):
        claims.append(
            {"id": f"c_{edge}", "fact_id": None, "edge_id": edge, "file": "f1", "corpus": "col1", "aud": None}
        )
    corrections = [("edge", "e_withheld", "wrong")]
    corrections += [("fact", n, rng.choice(["wrong", "restricted", "revealed"])) for n in rng.sample(nodes[:150], 25)]
    corrections += [
        ("edge", e, rng.choice(["wrong", "restricted", "revealed"])) for e in rng.sample(edge_ids[:300], 40)
    ]
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO corpus_files (id, corpus_id, filename, sha256) VALUES (:id, :corpus, :id, 'sha')"),
            [{"id": f, "corpus": c} for f, c in files],
        )
        conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES (:id, 'organization')"), [{"id": n} for n in nodes])
        conn.execute(
            sa.text("INSERT INTO edges (id, src, dst, type) VALUES (:id, :src, :dst, 'related_to')"),
            [{"id": e, "src": s, "dst": d} for (s, d), e in edges.items()],
        )
        conn.execute(
            sa.text(
                "INSERT INTO claims (id, fact_id, edge_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash, audience) "
                "VALUES (:id, :fact_id, :edge_id, :file, :corpus, 'sha', 'q', :id, :aud)"
            ),
            claims,
        )
        conn.execute(
            sa.text(
                "INSERT INTO corrections (subject_kind, subject_id, natural_keys, verdict, reason, decided_by) "
                "VALUES (:kind, :id, '{}', :verdict, 'r', 'tester')"
            ),
            [{"kind": k, "id": i, "verdict": v} for k, i, v in corrections],
        )


def _scope(readable, audience_pairs=(), tiered_hidden=()):
    scope = collection_scope(readable)
    scope.__dict__["_audience_context"] = (list(tiered_hidden), list(audience_pairs))
    return scope


READERS = {
    "admin": lambda: _scope(None),
    "broad": lambda: _scope(["col0", "col2", "col3", "col4"], ["col4:execs"], tiered_hidden=["col3"]),
    "narrow": lambda: _scope(["col1"]),
    "zero_acl": lambda: _scope([]),
}


def _rows(engine, cte: Sql, **params) -> set[tuple[str, bool]]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(f"WITH {cte.text} SELECT subject_id, is_revealed FROM visible"), {**cte.params, **params}
        )
        return {(r[0], bool(r[1])) for r in rows}


@pytest.fixture
def seeded(tmp_path, monkeypatch, pg_engine_at_head):
    from src import db_pg
    from src.repositories import graph_repo
    from tests.db_pg._schema_replay import url_string

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine_at_head))
    db_pg.dispose()
    engine = db_pg.get_engine()
    _seed_graph(engine)
    repo = graph_repo()
    repo.rebuild_collection_stats()
    return engine, repo


@pytest.mark.parametrize("mode", ["any_evidence", "all_evidence"])
def test_visible_nodes_match_reference_for_every_reader(seeded, monkeypatch, mode):
    engine, repo = seeded
    monkeypatch.setattr(scope_module, "_visibility_mode", lambda: mode)
    sizes = {}
    for name, make in READERS.items():
        expected = _rows(engine, _reference_visible_cte(make()))
        actual = _rows(engine, repo._visible_nodes_for_corpus_cte(make(), all_collections=True, materialized=True))
        assert actual == expected, name
        sizes[name] = len(expected)
    assert sizes["zero_acl"] < sizes["narrow"] < sizes["broad"] < sizes["admin"]


@pytest.mark.parametrize("mode", ["any_evidence", "all_evidence"])
def test_visible_nodes_for_one_collection_match_reference(seeded, monkeypatch, mode):
    engine, repo = seeded
    monkeypatch.setattr(scope_module, "_visibility_mode", lambda: mode)
    for name, make in READERS.items():
        for corpus_id in ("col1", "col5"):
            expected = _rows(engine, _reference_visible_cte(make(), corpus_id), corpus_id=corpus_id)
            actual = _rows(engine, repo._visible_nodes_for_corpus_cte(make()), corpus_id=corpus_id)
            assert actual == expected, (name, corpus_id)


def test_endpoint_evidence_respects_withheld_edges(seeded, monkeypatch):
    engine, repo = seeded
    monkeypatch.setattr(scope_module, "_visibility_mode", lambda: "any_evidence")
    visible = {
        s for s, _ in _rows(engine, repo._visible_nodes_for_corpus_cte(READERS["narrow"](), all_collections=True))
    }
    assert "n_endpoint_ok" in visible
    assert "n_endpoint_withheld" not in visible
