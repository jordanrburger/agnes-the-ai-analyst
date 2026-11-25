from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = "package_id, document, schema, measured_at, published_at, received_at, received_by"


def _row(row: Any) -> dict[str, Any]:
    return dict(row)


class DataPackageQualityReportsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, package_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM data_package_quality_reports WHERE package_id = :p"),
                    {"p": package_id},
                )
                .mappings()
                .first()
            )
        return None if row is None else _row(row)

    def get_many(self, package_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not package_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM data_package_quality_reports WHERE package_id = ANY(:ids)"),
                    {"ids": list(package_ids)},
                )
                .mappings()
                .all()
            )
        return {r["package_id"]: _row(r) for r in rows}

    def put(
        self,
        package_id: str,
        document: dict[str, Any],
        *,
        schema: str,
        measured_at: datetime,
        published_at: datetime | None,
        received_by: str | None,
    ) -> dict[str, Any] | None:
        params = {
            "p": package_id,
            "d": json.dumps(document),
            "s": schema,
            "m": measured_at,
            "pub": published_at,
            "by": received_by,
        }
        sql = f"""INSERT INTO data_package_quality_reports
                      (package_id, document, schema, measured_at, published_at, received_at, received_by)
                  VALUES (:p, CAST(:d AS JSONB), :s, :m, :pub, CURRENT_TIMESTAMP, :by)
                  ON CONFLICT (package_id) DO UPDATE SET
                      document = EXCLUDED.document,
                      schema = EXCLUDED.schema,
                      measured_at = EXCLUDED.measured_at,
                      published_at = EXCLUDED.published_at,
                      received_at = EXCLUDED.received_at,
                      received_by = EXCLUDED.received_by
                  WHERE data_package_quality_reports.measured_at <= EXCLUDED.measured_at
                  RETURNING {_COLUMNS}"""
        with self._engine.begin() as conn:
            row = conn.execute(sa.text(sql), params).mappings().first()
        return None if row is None else _row(row)

    def delete(self, package_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM data_package_quality_reports WHERE package_id = :p"), {"p": package_id}
            )
        return result.rowcount > 0
