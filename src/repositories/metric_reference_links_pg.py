from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "metric_id, certified_query_id, reference_request, reference_request_hash, certification_id, "
    "last_comparison, last_compared_at, set_by, set_at"
)


class ReferenceNotCurrent(Exception):
    pass


def _lock_metric(conn: Connection, metric_id: str) -> None:
    from src.repositories.metric_approvals_pg import lock_metrics

    lock_metrics(conn, [metric_id])


def lock_link(conn: Connection, metric_id: str) -> dict[str, Any] | None:
    row = (
        conn.execute(
            sa.text(f"SELECT {_COLUMNS} FROM metric_reference_links WHERE metric_id = :id FOR UPDATE"),
            {"id": metric_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def lock_current_certification(conn: Connection, query_id: str, certification_id: str) -> dict[str, Any]:
    query = (
        conn.execute(
            sa.text(
                "SELECT definition_hash, owner_user_id FROM certified_queries "
                "WHERE id = :id AND deleted_at IS NULL FOR UPDATE"
            ),
            {"id": query_id},
        )
        .mappings()
        .first()
    )
    if query is None:
        raise ReferenceNotCurrent(query_id)
    cert = (
        conn.execute(
            sa.text(
                """
                SELECT id, definition_hash, reference_owner_user_id
                FROM certified_query_certifications
                WHERE certified_query_id = :id AND revoked_at IS NULL
                ORDER BY certified_at DESC, id DESC
                LIMIT 1
                FOR UPDATE
                """
            ),
            {"id": query_id},
        )
        .mappings()
        .first()
    )
    if (
        cert is None
        or cert["id"] != certification_id
        or cert["definition_hash"] != query["definition_hash"]
        or cert["reference_owner_user_id"] != query["owner_user_id"]
    ):
        raise ReferenceNotCurrent(certification_id)
    return dict(cert)


class MetricReferenceLinksPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, metric_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM metric_reference_links WHERE metric_id = :id"),
                    {"id": metric_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_for_query(self, certified_query_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM metric_reference_links "
                        "WHERE certified_query_id = :id ORDER BY metric_id"
                    ),
                    {"id": certified_query_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set(
        self,
        *,
        metric_id: str,
        certified_query_id: str,
        certification_id: str,
        reference_request: dict[str, Any],
        reference_request_hash: str,
        comparison: dict[str, Any],
        set_by: str,
        approval_id: str,
        approval_definition_hash: str,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            _lock_metric(conn, metric_id)
            lock_link(conn, metric_id)
            current = (
                conn.execute(
                    sa.text(
                        """
                        SELECT id, definition_hash FROM metric_approvals
                        WHERE metric_id = :id AND revoked_at IS NULL
                        ORDER BY approved_at DESC, id DESC
                        LIMIT 1
                        FOR UPDATE
                        """
                    ),
                    {"id": metric_id},
                )
                .mappings()
                .first()
            )
            if (
                current is None
                or current["id"] != approval_id
                or current["definition_hash"] != approval_definition_hash
            ):
                raise ReferenceNotCurrent(metric_id)
            lock_current_certification(conn, certified_query_id, certification_id)
            conn.execute(
                sa.text(
                    """
                    INSERT INTO metric_reference_links
                      (metric_id, certified_query_id, reference_request, reference_request_hash,
                       certification_id, last_comparison, last_compared_at, set_by, set_at)
                    VALUES
                      (:metric_id, :query_id, CAST(:request AS JSONB), :request_hash, :certification_id,
                       CAST(:comparison AS JSONB), CURRENT_TIMESTAMP, :set_by, CURRENT_TIMESTAMP)
                    ON CONFLICT (metric_id) DO UPDATE SET
                      certified_query_id = EXCLUDED.certified_query_id,
                      reference_request = EXCLUDED.reference_request,
                      reference_request_hash = EXCLUDED.reference_request_hash,
                      certification_id = EXCLUDED.certification_id,
                      last_comparison = EXCLUDED.last_comparison,
                      last_compared_at = EXCLUDED.last_compared_at,
                      set_by = EXCLUDED.set_by,
                      set_at = EXCLUDED.set_at
                    """
                ),
                {
                    "metric_id": metric_id,
                    "query_id": certified_query_id,
                    "request": json.dumps(reference_request),
                    "request_hash": reference_request_hash,
                    "certification_id": certification_id,
                    "comparison": json.dumps(comparison),
                    "set_by": set_by,
                },
            )
        return self.get(metric_id)  # type: ignore[return-value]

    def delete(self, metric_id: str) -> bool:
        with self._engine.begin() as conn:
            _lock_metric(conn, metric_id)
            result = conn.execute(
                sa.text("DELETE FROM metric_reference_links WHERE metric_id = :id"), {"id": metric_id}
            )
        return bool(result.rowcount)

    def lapse_inputs(self, certified_query_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            query = (
                conn.execute(
                    sa.text(
                        "SELECT id, slug, definition_hash, owner_user_id FROM certified_queries "
                        "WHERE id = :id AND deleted_at IS NULL"
                    ),
                    {"id": certified_query_id},
                )
                .mappings()
                .first()
            )
            cert = (
                conn.execute(
                    sa.text(
                        """
                        SELECT c.id, c.definition_hash, c.reference_owner_user_id, k.status AS check_status
                        FROM certified_query_certifications c
                        LEFT JOIN certified_query_checks k ON k.certification_id = c.id
                        WHERE c.certified_query_id = :id AND c.revoked_at IS NULL
                        ORDER BY c.certified_at DESC, c.id DESC
                        LIMIT 1
                        """
                    ),
                    {"id": certified_query_id},
                )
                .mappings()
                .first()
            )
        return {"query": dict(query) if query else None, "certification": dict(cert) if cert else None}
