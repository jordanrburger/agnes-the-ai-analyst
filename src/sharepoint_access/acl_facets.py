from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.sharepoint_access.scope import ReadScope, merge_params

STATEMENT_TIMEOUT_MS = 5_000
LABEL_CANDIDATES = (
    " AND fact_id = ANY(ARRAY(SELECT fact_id FROM node_aliases WHERE natural_key ILIKE :q"
    " UNION SELECT fact_id FROM counted WHERE fact_id ILIKE :q))"
)


def top_values(
    engine: Engine,
    scope: ReadScope,
    corpus_ids: list[str] | None,
    types: list[str],
    limit_per_type: int,
    q: str | None,
) -> dict[str, list[dict[str, Any]]]:
    from src.repositories.graph_pg import GraphPgRepository

    membership_vis = scope.acl_membership_visible("m")
    claim_vis = scope.audience_claims_visible("c")
    withheld = scope.facet_withheld("f.id")
    q_norm = (q or "").strip()
    label_candidates = LABEL_CANDIDATES if q_norm else ""
    counted_labels = scope.facet_labels(f"fact_id IN (SELECT fact_id FROM counted){label_candidates}")
    top_labels = scope.facet_labels("fact_id IN (SELECT fact_id FROM top)")
    params: dict[str, Any] = {
        "types": list(types),
        "limit_per_type": limit_per_type,
        **merge_params(membership_vis, claim_vis, withheld, counted_labels, top_labels),
    }
    corpus_filter = ""
    membership_filter = ""
    if corpus_ids is not None:
        corpus_filter = "c.corpus_id = ANY(:corpus_ids) AND "
        membership_filter = "m.corpus_id = ANY(:corpus_ids) AND "
        params["corpus_ids"] = list(corpus_ids)
    label_where = ""
    if q_norm:
        label_where = "WHERE label ILIKE :q"
        params["q"] = f"%{q_norm}%"
    tail = GraphPgRepository._facet_top_values_sql(
        q_present=bool(q_norm),
        label_where=label_where,
        counted_labels=counted_labels.text,
        top_labels=top_labels.text,
    )
    sql = sa.text(
        f"""
        WITH counted_from_membership AS (
            SELECT m.fact_id, SUM(m.documents_count) AS n
            FROM node_collection_acl_membership m
            WHERE {membership_filter}{membership_vis}
            GROUP BY m.fact_id
        ),
        scoped_claims AS (
            SELECT DISTINCT c.fact_id, c.corpus_file_id
            FROM claims c
            WHERE {corpus_filter}c.fact_id IS NOT NULL AND {claim_vis}
        ),
        counted_from_claims AS (
            SELECT fact_id, COUNT(DISTINCT corpus_file_id) AS n
            FROM scoped_claims
            GROUP BY fact_id
        ),
        counted AS (
            SELECT f.type AS type, m.fact_id AS fact_id, SUM(m.n) AS n
            FROM (
                SELECT fact_id, n FROM counted_from_membership
                UNION ALL
                SELECT fact_id, n FROM counted_from_claims
            ) m
            JOIN nodes f ON f.id = m.fact_id
            WHERE f.type = ANY(:types) AND {withheld}
            GROUP BY f.type, m.fact_id
        ),
        {tail}
        """
    )
    out: dict[str, list[dict[str, Any]]] = {t: [] for t in types}
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}"))
        for r in conn.execute(sql, params).mappings():
            out.setdefault(r["type"], []).append(
                {"fact_id": r["fact_id"], "label": r["label"], "document_count": int(r["n"])}
            )
    return out


def membership(
    engine: Engine, scope: ReadScope, corpus_ids: list[str], fact_ids: list[str]
) -> dict[str, dict[str, list[str]]]:
    membership_vis = scope.acl_membership_visible("m")
    claim_vis = scope.audience_claims_visible("c")
    labels = scope.facet_labels("fact_id = ANY(:fact_ids)")
    withheld = scope.facet_withheld("f.id")
    sql = sa.text(
        f"""
        SELECT DISTINCT s.corpus_id AS corpus_id, f.type AS type, COALESCE(a.label, f.id) AS label
        FROM (
            SELECT m.corpus_id, m.fact_id FROM node_collection_acl_membership m
            WHERE m.corpus_id = ANY(:corpus_ids) AND m.fact_id = ANY(:fact_ids) AND {membership_vis}
            UNION
            SELECT c.corpus_id, c.fact_id FROM claims c
            WHERE c.corpus_id = ANY(:corpus_ids) AND c.fact_id = ANY(:fact_ids) AND {claim_vis}
        ) s
        JOIN nodes f ON f.id = s.fact_id
        LEFT JOIN ({labels}) a ON a.fact_id = f.id
        WHERE {withheld}
        """
    )
    params = {
        "corpus_ids": list(corpus_ids),
        "fact_ids": list(fact_ids),
        **merge_params(membership_vis, claim_vis, labels, withheld),
    }
    out: dict[str, dict[str, list[str]]] = {}
    with engine.connect() as conn:
        for r in conn.execute(sql, params).mappings():
            out.setdefault(r["corpus_id"], {}).setdefault(r["type"], []).append(r["label"])
    return out


def rebuild(engine: Engine, corpus_ids: list[str] | None = None) -> dict[str, int]:
    if corpus_ids is None:
        with engine.connect() as conn:
            targets = sorted(
                conn.execute(
                    sa.text("SELECT corpus_id FROM claims UNION SELECT corpus_id FROM node_collection_acl_membership")
                ).scalars()
            )
    else:
        targets = sorted(set(corpus_ids))
    rows = 0
    for corpus_id in targets:
        with engine.begin() as conn:
            rows += int(conn.execute(sa.text("SELECT ncam_rebuild(:cid)"), {"cid": corpus_id}).scalar() or 0)
    return {"collections_rebuilt": len(targets), "rows_written": rows}


def lock_claim_files(conn: Connection, file_ids: list[str | None]) -> None:
    distinct = sorted({f for f in file_ids if f})
    if len(distinct) > 1:
        conn.execute(sa.text("SELECT ncam_lock_claim_files(:ids)"), {"ids": distinct})
