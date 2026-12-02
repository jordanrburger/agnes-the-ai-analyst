from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.ingest.embeddings import configured_vector_key
from src.search.vector_columns import column_counts
from src.service_accounts import HUMAN_KIND
from src.sql_ident import quote_ident

_STATE_ID = "default"


def _scope_collections(config: Any) -> list[str]:
    try:
        scopes = json.loads(config).get("scopes") if isinstance(config, str) else config.get("scopes")
    except (ValueError, AttributeError):
        return []
    if not isinstance(scopes, list):
        return []
    return [str(s["collection_id"]) for s in scopes if isinstance(s, dict) and s.get("collection_id")]


_VIEW_RE = re.compile(r"^ops_[a-z0-9_]{1,56}$")

_RECENT_LIMIT = 500

_ACTOR_CLASS = (
    "CASE WHEN a.user_id IS NULL THEN 'service' "
    "WHEN u.id IS NULL THEN 'unknown' "
    f"WHEN u.kind <> '{HUMAN_KIND}' THEN 'service' "
    "WHEN cardinality(CAST(:domains AS text[])) = 0 THEN 'human_unclassified' "
    "WHEN lower(split_part(u.email, '@', 2)) = ANY(CAST(:domains AS text[])) THEN 'own' ELSE 'outside' END"
)

_CHANGES = (
    "FROM audit_log a "
    "JOIN unnest(CAST(:actions AS text[]), CAST(:kinds AS text[])) AS m(action, change_kind) ON m.action = a.action "
    "LEFT JOIN users u ON u.id = a.user_id "
    "WHERE a.timestamp >= :since AND a.action = ANY(CAST(:actions AS text[])) AND a.result = 'success'"
)

_CHANGES_DAILY = (
    "SELECT CAST((a.timestamp AT TIME ZONE 'UTC') AS date) AS day, m.change_kind, "
    f"{_ACTOR_CLASS} AS actor_class, count(*) AS n, count(DISTINCT a.user_id) FILTER (WHERE u.kind = '{HUMAN_KIND}') AS distinct_actors "
    f"{_CHANGES} GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
)

_CHANGES_RECENT = (
    "SELECT a.id, a.timestamp AS created_at, m.change_kind, a.action, "
    f"{_ACTOR_CLASS} AS actor_class, "
    "CASE WHEN a.action = 'memory.proposal_decide' "
    "AND a.resource ~ '^improvement_proposal:[A-Za-z0-9_-]{1,64}$' "
    "THEN split_part(a.resource, ':', 2) END AS target_id "
    f"{_CHANGES} AND a.id ~ '^[A-Za-z0-9_-]{{1,64}}$' ORDER BY a.timestamp DESC, a.id LIMIT {_RECENT_LIMIT}"
)

_CHANGE_SQL = {"change_events_daily": _CHANGES_DAILY, "change_events_recent": _CHANGES_RECENT}

_GRAPH_SEARCH_DAILY = (
    "SELECT CAST((a.timestamp AT TIME ZONE 'UTC') AS date) AS day, a.action AS action, count(*) AS calls, "
    "count(*) FILTER (WHERE (a.params->>'result_count')::int = 0) AS empty_calls, "
    "percentile_disc(0.5) WITHIN GROUP (ORDER BY (a.params->>'result_count')::int) AS results_p50, "
    "percentile_disc(0.95) WITHIN GROUP (ORDER BY (a.params->>'result_count')::int) AS results_p95, "
    f"count(DISTINCT a.user_id) FILTER (WHERE u.kind = '{HUMAN_KIND}') AS distinct_users "
    "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
    "WHERE a.timestamp >= :since AND a.action = 'graph.search' AND (a.result IS NULL OR a.result = 'success') "
    "AND a.params->>'result_count' ~ '^[0-9]{1,9}$' GROUP BY 1, 2 ORDER BY 1, 2"
)

_GRAPH_SIZE_TOTALS = (
    "WITH stats AS (SELECT nodes_count, edges_count, claims_count, documents_with_claims FROM graph_collection_stats), "
    "live AS (SELECT count(DISTINCT fact_id) AS nodes_count, count(DISTINCT edge_id) AS edges_count, "
    "count(*) AS claims_count, count(DISTINCT corpus_file_id) AS documents_with_claims "
    "FROM claims WHERE NOT EXISTS (SELECT 1 FROM stats) GROUP BY corpus_id), "
    "per_collection AS (SELECT * FROM stats UNION ALL SELECT * FROM live) "
    "SELECT COALESCE(SUM(nodes_count), 0) AS nodes, COALESCE(SUM(edges_count), 0) AS edges, "
    "COALESCE(SUM(claims_count), 0) AS claims, COALESCE(SUM(documents_with_claims), 0) AS documents_with_claims "
    "FROM per_collection"
)

_GRAPH_COVERAGE_TOTALS = (
    "WITH inventory AS (SELECT cf.id AS file_id FROM corpus_files cf "
    "JOIN corpus_file_sources cfs ON cfs.corpus_file_id = cf.id "
    "WHERE cf.processing_status = 'indexed' AND cfs.source_doc_id IS NOT NULL), "
    "latest AS (SELECT DISTINCT ON (e.file_id) e.file_id, e.units, e.rows, e.rows_quoted, e.rows_tied, "
    "e.flagged_units, e.second_pass FROM extraction_coverage e JOIN inventory i ON i.file_id = e.file_id "
    "ORDER BY e.file_id, e.created_at DESC, e.id) "
    "SELECT (SELECT count(*) FROM inventory) AS documents_total, "
    "count(*) AS documents_extracted, COALESCE(SUM(units), 0) AS units, "
    'COALESCE(SUM(flagged_units), 0) AS flagged_units, COALESCE(SUM(rows), 0) AS "rows", '
    "COALESCE(SUM(rows_quoted), 0) AS rows_quoted, COALESCE(SUM(rows_tied), 0) AS rows_tied, "
    "count(*) FILTER (WHERE second_pass->>'calls' ~ '^[0-9]{1,9}$' AND (second_pass->>'calls')::int > 0) "
    "AS second_pass_documents FROM latest"
)

_ONBOARDING_CONNECTIONS = "SELECT config, source_type, created_at FROM source_connections"
_ONBOARDING_RUNS = (
    "SELECT c.source_type AS source_kind, min(r.started_at) AS started_at, min(r.finished_at) AS finished_at "
    "FROM extraction_runs r JOIN source_connections c ON c.id = r.connection_id "
    "WHERE r.status = 'done' AND r.parent_run_id IS NULL GROUP BY 1"
)
_ONBOARDING_FIRST_CLAIM = (
    "SELECT min(created_at) FROM claims WHERE corpus_id = ANY(CAST(:collections AS text[])) AND created_at >= :since"
)
_ONBOARDING_FIRST_READ = (
    "SELECT min(a.timestamp) FROM audit_log a WHERE a.action = ANY(CAST(:reads AS text[])) AND a.timestamp >= :since"
)
_ONBOARDING_CHANGES = (
    "SELECT count(*) FROM audit_log a JOIN users u ON u.id = a.user_id "
    "WHERE a.action = ANY(CAST(:actions AS text[])) AND a.result = 'success' AND u.kind = :human "
    "AND a.timestamp >= :since AND a.timestamp < :until"
)

_GRAPH_SIZE_STATEMENT_TIMEOUT_MS = 30_000

_SEARCH_INDEX_STATEMENT_TIMEOUT_MS = 15_000
_SEARCH_INDEX_SAMPLE_ROWS = 50_000
_SEARCH_INDEX_MIN_SAMPLE_PERCENT = 0.01
_PGVECTOR_INSTALLED = "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
_POSTGRES_MAJOR = "SELECT current_setting('server_version_num')::int / 10000"
_CHUNKS_TOTAL_ESTIMATE = "SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE oid = 'corpus_chunks'::regclass"
_CHUNKS_EMBEDDED_SAMPLE = (
    "SELECT count(*) AS seen, count(*) FILTER (WHERE COALESCE({counts}, false) OR EXISTS (SELECT 1 "
    "FROM corpus_chunk_vectors v WHERE v.chunk_id = c.id AND v.model = :model)) AS embedded FROM corpus_chunks c"
)
_ARTIFACT_SECTIONS_EMBEDDED = "SELECT count(*) AS seen, count(embedding) AS embedded FROM artifact_search_sections"

_STATE_COLUMNS = (
    "provisioned_at",
    "provisioned_slug",
    "last_attempt_at",
    "last_success_at",
    "last_error_class",
    "consecutive_failures",
    "paused",
    "tables",
)

_WRITABLE_STATE = tuple(c for c in _STATE_COLUMNS if c != "tables")


class OpsExportPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def state(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {', '.join(_STATE_COLUMNS)} FROM ops_export_state WHERE id = :id"),
                    {"id": _STATE_ID},
                )
                .mappings()
                .first()
            )
        if row is None:
            return {
                "provisioned_at": None,
                "provisioned_slug": None,
                "last_attempt_at": None,
                "last_success_at": None,
                "last_error_class": None,
                "consecutive_failures": 0,
                "paused": False,
                "tables": {},
            }
        out = dict(row)
        if isinstance(out["tables"], str):
            out["tables"] = json.loads(out["tables"])
        return out

    def set_state(self, **values: Any) -> None:
        unknown = sorted(set(values) - set(_WRITABLE_STATE))
        if unknown:
            raise ValueError(f"unknown ops export state column(s): {', '.join(unknown)}")
        if not values:
            return
        cols = ", ".join(["id", *values])
        binds = ", ".join([":id", *(f":{c}" for c in values)])
        sets = [
            "provisioned_at = COALESCE(ops_export_state.provisioned_at, EXCLUDED.provisioned_at)"
            if c == "provisioned_at"
            else f"{c} = EXCLUDED.{c}"
            for c in values
        ]
        sets.append("updated_at = current_timestamp")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"INSERT INTO ops_export_state ({cols}) VALUES ({binds}) "
                    f"ON CONFLICT (id) DO UPDATE SET {', '.join(sets)}"
                ),
                {"id": _STATE_ID, **values},
            )

    def is_provisioned(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT provisioned_at IS NOT NULL FROM ops_export_state WHERE id = :id"),
                    {"id": _STATE_ID},
                ).scalar()
            )

    def claim_run(self, holder: str, *, now: datetime, ttl_s: int) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO ops_export_state (id) VALUES (:id) ON CONFLICT (id) DO NOTHING"),
                {"id": _STATE_ID},
            )
            claimed = conn.execute(
                sa.text(
                    "UPDATE ops_export_state SET run_claim_holder = :holder, run_claim_until = :until "
                    "WHERE id = :id AND (run_claim_until IS NULL OR run_claim_until < :now OR run_claim_holder = :holder) "
                    "RETURNING id"
                ),
                {"id": _STATE_ID, "holder": holder, "now": now, "until": now + timedelta(seconds=int(ttl_s))},
            ).first()
        return claimed is not None

    def release_run(self, holder: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE ops_export_state SET run_claim_holder = NULL, run_claim_until = NULL "
                    "WHERE id = :id AND run_claim_holder = :holder"
                ),
                {"id": _STATE_ID, "holder": holder},
            )

    def reset_run_state(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE ops_export_state SET tables = '{}'::jsonb, last_success_at = NULL, last_attempt_at = NULL, "
                    "last_error_class = NULL, consecutive_failures = 0, paused = false, "
                    "updated_at = current_timestamp WHERE id = :id"
                ),
                {"id": _STATE_ID},
            )

    def record_table(self, table: str, outcome: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO ops_export_state (id, tables) VALUES (:id, jsonb_build_object(CAST(:table AS text), CAST(:outcome AS jsonb))) "
                    "ON CONFLICT (id) DO UPDATE SET "
                    "tables = ops_export_state.tables || jsonb_build_object(CAST(:table AS text), CAST(:outcome AS jsonb)), "
                    "updated_at = current_timestamp"
                ),
                {"id": _STATE_ID, "table": table, "outcome": json.dumps(outcome)},
            )

    def ops_view_columns(self) -> dict[str, list[dict[str, str]]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT c.table_name, c.column_name, c.data_type FROM information_schema.columns c "
                    "JOIN pg_views v ON v.viewname::text = c.table_name::text AND v.schemaname::text = c.table_schema::text "
                    "WHERE c.table_schema = current_schema() AND c.table_name LIKE 'ops\\_%' ESCAPE '\\' "
                    "ORDER BY c.table_name, c.ordinal_position"
                )
            ).all()
        views: dict[str, list[dict[str, str]]] = {}
        for view, column, data_type in rows:
            if _VIEW_RE.fullmatch(view):
                views.setdefault(view, []).append({"name": column, "type": data_type})
        return views

    def read_view(
        self,
        view: str,
        columns: list[dict[str, str]],
        *,
        since_day: date | None = None,
        since_column: str = "day",
    ) -> list[dict[str, Any]]:
        if not _VIEW_RE.fullmatch(view):
            raise ValueError("not an ops view")
        statement = f"SELECT * FROM {quote_ident(view)}"
        params: dict[str, Any] = {}
        if since_day is not None and any(c["name"] == since_column for c in columns):
            statement += f" WHERE {quote_ident(since_column)} >= :since_day"
            params["since_day"] = (
                since_day if since_column == "day" else datetime.combine(since_day, time.min, tzinfo=UTC)
            )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(statement), params).mappings().all()]

    def change_events(
        self, table: str, *, since: datetime, kinds: Mapping[str, str], own_domains: Sequence[str]
    ) -> list[dict[str, Any]]:
        query = sa.text(_CHANGE_SQL[table])
        params = {"actions": list(kinds), "kinds": list(kinds.values()), "domains": list(own_domains), "since": since}
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query, params).mappings().all()]

    def graph_size_totals(self) -> dict[str, int]:
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_GRAPH_SIZE_STATEMENT_TIMEOUT_MS}"))
            row = conn.execute(sa.text(_GRAPH_SIZE_TOTALS)).mappings().one()
        return {name: int(value) for name, value in row.items()}

    def graph_coverage_totals(self) -> dict[str, int]:
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_GRAPH_SIZE_STATEMENT_TIMEOUT_MS}"))
            row = conn.execute(sa.text(_GRAPH_COVERAGE_TOTALS)).mappings().one()
        return {name: int(value) for name, value in row.items()}

    def graph_onboarding(self, *, actions: Sequence[str], reads: Sequence[str]) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_GRAPH_SIZE_STATEMENT_TIMEOUT_MS}"))
            kinds: dict[str, dict[str, Any]] = {}
            for row in conn.execute(sa.text(_ONBOARDING_CONNECTIONS)).mappings():
                kind = kinds.setdefault(row["source_type"], {"created_at": row["created_at"], "collections": set()})
                kind["created_at"] = min(kind["created_at"], row["created_at"])
                kind["collections"].update(_scope_collections(row["config"]))
            runs = {r["source_kind"]: r for r in conn.execute(sa.text(_ONBOARDING_RUNS)).mappings()}
            now = conn.execute(sa.text("SELECT CURRENT_TIMESTAMP")).scalar_one()
            rows = []
            for name in sorted(kinds):
                created = kinds[name]["created_at"]
                collections = sorted(kinds[name]["collections"])
                first_claim = (
                    conn.execute(
                        sa.text(_ONBOARDING_FIRST_CLAIM), {"collections": collections, "since": created}
                    ).scalar()
                    if collections
                    else None
                )
                first_read = conn.execute(
                    sa.text(_ONBOARDING_FIRST_READ), {"reads": list(reads), "since": created}
                ).scalar()
                changes = conn.execute(
                    sa.text(_ONBOARDING_CHANGES),
                    {"actions": list(actions), "human": HUMAN_KIND, "since": created, "until": first_read or now},
                ).scalar()
                run = runs.get(name)
                rows.append(
                    {
                        "source_kind": name,
                        "connection_created_at": created,
                        "first_extraction_started_at": run["started_at"] if run else None,
                        "first_extraction_completed_at": run["finished_at"] if run else None,
                        "first_node_at": first_claim,
                        "first_graph_read_at": first_read,
                        "admin_changes_before_first_read": int(changes or 0),
                    }
                )
        return rows

    def search_index_stats(self) -> dict[str, int | bool]:
        model = configured_vector_key()
        counts, params = column_counts(model, "c") if model else ("c.embedding IS NOT NULL", {})
        embedded = _CHUNKS_EMBEDDED_SAMPLE.format(counts=counts)
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_SEARCH_INDEX_STATEMENT_TIMEOUT_MS}"))
            installed = bool(conn.execute(sa.text(_PGVECTOR_INSTALLED)).scalar())
            major = int(conn.execute(sa.text(_POSTGRES_MAJOR)).scalar())
            total = int(conn.execute(sa.text(_CHUNKS_TOTAL_ESTIMATE)).scalar() or 0)
            if total > _SEARCH_INDEX_SAMPLE_ROWS:
                percent = max(_SEARCH_INDEX_MIN_SAMPLE_PERCENT, 100 * _SEARCH_INDEX_SAMPLE_ROWS / total)
                sample = f"{embedded} TABLESAMPLE SYSTEM ({percent:.6f})"
            else:
                sample = embedded
            chunks = conn.execute(sa.text(sample), {**params, "model": model}).mappings().one()
            sections = conn.execute(sa.text(_ARTIFACT_SECTIONS_EMBEDDED)).mappings().one()
        if total <= _SEARCH_INDEX_SAMPLE_ROWS:
            total = int(chunks["seen"])
        chunks_share = chunks["embedded"] / chunks["seen"] if chunks["seen"] else 0
        sections_share = sections["embedded"] / sections["seen"] if sections["seen"] else 0
        return {
            "pgvector_installed": installed,
            "postgres_major": major,
            "chunks_total_estimate": total,
            "chunks_embedded_estimate": round(total * chunks_share),
            "artifact_sections_embedded_percent": round(100 * sections_share),
        }

    def graph_search_daily(self, *, since: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(_GRAPH_SEARCH_DAILY), {"since": since}).mappings().all()]
