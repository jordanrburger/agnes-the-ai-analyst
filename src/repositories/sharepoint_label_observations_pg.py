from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

import sqlalchemy as sa
from sqlalchemy.engine import Engine

CONCLUSIVE = "('labelled', 'no_label', 'unreadable_encrypted', 'unsupported_type')"
PURGED = "('skip_label', 'skip_unreadable')"
SKIPPED = "('skip_label', 'skip_unreadable', 'skip_unread')"
SAMPLE_LIMIT = 50
_READ_NOW = f"EXCLUDED.outcome IN {CONCLUSIVE}"
_CHANGED = f"{_READ_NOW} AND t.last_conclusive_at IS NOT NULL AND t.label_ids IS DISTINCT FROM EXCLUDED.label_ids"


def _keep_unless_read(column: str) -> str:
    return f"{column} = CASE WHEN {_READ_NOW} THEN EXCLUDED.{column} ELSE t.{column} END"


_UPSERT = sa.text(
    f"""
    INSERT INTO sharepoint_label_observations AS t (
        connection_id, item_id, scope_id, drive_id, outcome, label_ids, http_status, error_code, latency_ms,
        ext, size_bytes, ctag, etag, decision, purged_at, reads, first_seen_at, last_seen_at, last_conclusive_at
    ) VALUES (
        :connection_id, :item_id, :scope_id, :drive_id, CAST(:outcome AS varchar), CAST(:label_ids AS jsonb), :http_status,
        :error_code, :latency_ms, :ext, :size_bytes, :ctag, :etag, :decision,
        CASE WHEN :purged THEN now() END, 1, now(), now(),
        CASE WHEN CAST(:outcome AS varchar) IN {CONCLUSIVE} THEN now() END
    )
    ON CONFLICT (connection_id, item_id) DO UPDATE SET
        prev_label_ids = CASE WHEN {_CHANGED} THEN t.label_ids ELSE t.prev_label_ids END,
        prev_ctag = CASE WHEN {_CHANGED} THEN t.ctag ELSE t.prev_ctag END,
        label_changed_at = CASE WHEN {_CHANGED} THEN now() ELSE t.label_changed_at END,
        {_keep_unless_read("label_ids")},
        {_keep_unless_read("ext")},
        {_keep_unless_read("size_bytes")},
        {_keep_unless_read("ctag")},
        {_keep_unless_read("etag")},
        last_conclusive_at = CASE WHEN {_READ_NOW} THEN now() ELSE t.last_conclusive_at END,
        scope_id = EXCLUDED.scope_id,
        drive_id = EXCLUDED.drive_id,
        outcome = EXCLUDED.outcome,
        http_status = EXCLUDED.http_status,
        error_code = EXCLUDED.error_code,
        latency_ms = EXCLUDED.latency_ms,
        decision = EXCLUDED.decision,
        purged_at = CASE WHEN NOT ({_READ_NOW}) THEN t.purged_at
                         WHEN EXCLUDED.decision IN {PURGED} THEN COALESCE(EXCLUDED.purged_at, t.purged_at) END,
        reads = t.reads + 1,
        last_seen_at = now()
    """
)

_ITEM_COLUMNS = (
    "item_id, drive_id, scope_id, ext, outcome, label_ids, decision, purged_at, reads, http_status, error_code, "
    "latency_ms, size_bytes, ctag, etag, prev_label_ids, prev_ctag, label_changed_at, first_seen_at, last_seen_at"
)
_CTAG_MOVED = "CASE WHEN label_changed_at IS NULL THEN NULL ELSE prev_ctag IS DISTINCT FROM ctag END"


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _item(row: Any) -> Dict[str, Any]:
    out = dict(row._mapping)
    for key in ("purged_at", "label_changed_at", "first_seen_at", "last_seen_at"):
        out[key] = _iso(out[key])
    return out


def _counts(rows: Any) -> Dict[str, int]:
    return {str(key): int(count) for key, count in rows}


class SharepointLabelObservationsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, row: Dict[str, Any]) -> None:
        params = {**row, "label_ids": json.dumps(row["label_ids"])}
        with self._engine.begin() as conn:
            conn.execute(_UPSERT, params)

    def get(self, connection_id: str, item_id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT {_ITEM_COLUMNS}, {_CTAG_MOVED} AS ctag_moved FROM sharepoint_label_observations "
                    "WHERE connection_id = :cid AND item_id = :iid"
                ),
                {"cid": connection_id, "iid": item_id},
            ).first()
        return _item(row) if row is not None else None

    def summary(self, connection_id: str) -> Dict[str, Any]:
        params = {"cid": connection_id}
        with self._engine.connect() as conn:
            totals = conn.execute(
                sa.text(
                    "SELECT count(*) AS items, coalesce(sum(reads), 0) AS reads, min(first_seen_at) AS first_seen_at, "
                    f"max(last_seen_at) AS last_seen_at, count(purged_at) AS purged, "
                    f"count(*) FILTER (WHERE decision IN {SKIPPED}) AS skipped, "
                    "count(*) FILTER (WHERE decision = 'audit_only') AS would_skip "
                    "FROM sharepoint_label_observations WHERE connection_id = :cid"
                ),
                params,
            ).one()
            by_outcome = _counts(
                conn.execute(
                    sa.text(
                        "SELECT outcome, count(*) FROM sharepoint_label_observations WHERE connection_id = :cid "
                        "GROUP BY outcome"
                    ),
                    params,
                )
            )
            by_decision = _counts(
                conn.execute(
                    sa.text(
                        "SELECT decision, count(*) FROM sharepoint_label_observations WHERE connection_id = :cid "
                        "GROUP BY decision"
                    ),
                    params,
                )
            )
            by_label = _counts(
                conn.execute(
                    sa.text(
                        "SELECT label, count(*) FROM sharepoint_label_observations, "
                        "LATERAL jsonb_array_elements_text(label_ids) AS label "
                        "WHERE connection_id = :cid AND outcome = 'labelled' GROUP BY label ORDER BY 2 DESC"
                    ),
                    params,
                )
            )
            by_scope = [
                dict(r._mapping)
                for r in conn.execute(
                    sa.text(
                        "SELECT scope_id, count(*) AS items, count(*) FILTER (WHERE outcome = 'labelled') AS labelled, "
                        f"count(*) FILTER (WHERE decision IN {SKIPPED}) AS skipped, "
                        "count(*) FILTER (WHERE decision = 'audit_only') AS would_skip "
                        "FROM sharepoint_label_observations WHERE connection_id = :cid "
                        "GROUP BY scope_id ORDER BY scope_id"
                    ),
                    params,
                )
            ]
            by_extension = [
                dict(r._mapping)
                for r in conn.execute(
                    sa.text(
                        "SELECT ext, outcome, count(*) AS count FROM sharepoint_label_observations "
                        "WHERE connection_id = :cid AND outcome IN ('unreadable_encrypted', 'unsupported_type') "
                        "GROUP BY ext, outcome ORDER BY count(*) DESC, ext"
                    ),
                    params,
                )
            ]
            changes = conn.execute(
                sa.text(
                    "SELECT count(*) AS total, "
                    "count(*) FILTER (WHERE prev_ctag IS DISTINCT FROM ctag) AS ctag_moved, "
                    "count(*) FILTER (WHERE prev_ctag IS NOT DISTINCT FROM ctag) AS ctag_unchanged "
                    "FROM sharepoint_label_observations WHERE connection_id = :cid AND label_changed_at IS NOT NULL"
                ),
                params,
            ).one()
            sample = [
                _item(r)
                for r in conn.execute(
                    sa.text(
                        f"SELECT {_ITEM_COLUMNS}, {_CTAG_MOVED} AS ctag_moved FROM sharepoint_label_observations "
                        f"WHERE connection_id = :cid AND label_changed_at IS NOT NULL AND outcome IN {CONCLUSIVE} "
                        "ORDER BY label_changed_at DESC LIMIT :limit"
                    ),
                    {**params, "limit": SAMPLE_LIMIT},
                )
            ]
        return {
            "totals": {
                "items": int(totals.items),
                "reads": int(totals.reads),
                "skipped": int(totals.skipped),
                "would_skip": int(totals.would_skip),
                "purged": int(totals.purged),
                "first_seen_at": _iso(totals.first_seen_at),
                "last_seen_at": _iso(totals.last_seen_at),
            },
            "by_outcome": by_outcome,
            "by_decision": by_decision,
            "by_label": by_label,
            "by_scope": by_scope,
            "by_extension": by_extension,
            "label_changes": {
                "total": int(changes.total),
                "ctag_moved": int(changes.ctag_moved),
                "ctag_unchanged": int(changes.ctag_unchanged),
                "sample": sample,
            },
        }

    def items(
        self,
        connection_id: str,
        *,
        outcome: Optional[str] = None,
        decision: Optional[str] = None,
        label_id: Optional[str] = None,
        scope_id: Optional[str] = None,
        ext: Optional[str] = None,
        changed: Optional[bool] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        clauses = ["connection_id = :cid"]
        params: Dict[str, Any] = {"cid": connection_id}
        for column, value in (("outcome", outcome), ("decision", decision), ("scope_id", scope_id), ("ext", ext)):
            if value is not None:
                clauses.append(f"{column} = :{column}")
                params[column] = value
        if label_id is not None:
            clauses.append(f"label_ids ? :label_id AND outcome IN {CONCLUSIVE}")
            params["label_id"] = label_id.lower()
        if changed is not None:
            clauses.append("label_changed_at IS NOT NULL" if changed else "label_changed_at IS NULL")
        where = " AND ".join(clauses)
        with self._engine.connect() as conn:
            total = conn.execute(
                sa.text(f"SELECT count(*) FROM sharepoint_label_observations WHERE {where}"), params
            ).scalar_one()
            rows = conn.execute(
                sa.text(
                    f"SELECT {_ITEM_COLUMNS}, {_CTAG_MOVED} AS ctag_moved FROM sharepoint_label_observations "
                    f"WHERE {where} ORDER BY last_seen_at DESC, item_id LIMIT :limit OFFSET :offset"
                ),
                {**params, "limit": limit, "offset": offset},
            )
            items = [_item(r) for r in rows]
        return items, int(total)
