from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class MetricExecutionPoliciesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, metric_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT metric_id, refresh_on_open, filterable_dimensions, reader_time_range, updated_by, updated_at "
                        "FROM metric_execution_policies WHERE metric_id = :metric_id"
                    ),
                    {"metric_id": metric_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_all(self) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT metric_id, refresh_on_open, filterable_dimensions, reader_time_range "
                        "FROM metric_execution_policies"
                    )
                )
                .mappings()
                .all()
            )
        return {r["metric_id"]: dict(r) for r in rows}

    def refresh_on_open_ids(self, metric_ids: list[str] | None = None) -> set[str]:
        if metric_ids is None:
            with self._engine.connect() as conn:
                rows = conn.execute(
                    sa.text("SELECT metric_id FROM metric_execution_policies WHERE refresh_on_open")
                ).all()
            return {r[0] for r in rows}
        ids = sorted({str(m) for m in metric_ids if m})
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT metric_id FROM metric_execution_policies WHERE refresh_on_open AND metric_id = ANY(:ids)"
                ),
                {"ids": ids},
            ).all()
        return {r[0] for r in rows}

    def set_refresh_on_open(self, metric_id: str, refresh_on_open: bool, updated_by: str | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO metric_execution_policies (metric_id, refresh_on_open, updated_by, updated_at)
                    VALUES (:metric_id, :refresh_on_open, :updated_by, CURRENT_TIMESTAMP)
                    ON CONFLICT (metric_id) DO UPDATE SET
                        refresh_on_open = EXCLUDED.refresh_on_open,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = CURRENT_TIMESTAMP
                    """
                ),
                {"metric_id": metric_id, "refresh_on_open": refresh_on_open, "updated_by": updated_by},
            )
        return self.get(metric_id)  # type: ignore[return-value]

    def set_filter_policy(
        self, metric_id: str, filterable_dimensions: list[str], reader_time_range: bool, updated_by: str | None
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO metric_execution_policies
                        (metric_id, filterable_dimensions, reader_time_range, updated_by, updated_at)
                    VALUES (:metric_id, CAST(:dimensions AS jsonb), :reader_time_range, :updated_by, CURRENT_TIMESTAMP)
                    ON CONFLICT (metric_id) DO UPDATE SET
                        filterable_dimensions = EXCLUDED.filterable_dimensions,
                        reader_time_range = EXCLUDED.reader_time_range,
                        updated_by = EXCLUDED.updated_by,
                        updated_at = CURRENT_TIMESTAMP
                    """
                ),
                {
                    "metric_id": metric_id,
                    "dimensions": json.dumps(list(filterable_dimensions)),
                    "reader_time_range": reader_time_range,
                    "updated_by": updated_by,
                },
            )
        return self.get(metric_id)  # type: ignore[return-value]

    def delete(self, metric_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM metric_execution_policies WHERE metric_id = :metric_id"),
                {"metric_id": metric_id},
            )
