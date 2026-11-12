from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class MetricOwnersPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, metric_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        SELECT o.metric_id, o.owner_user_id, u.email AS owner_email, u.name AS owner_name,
                               o.assigned_by, o.assigned_at
                        FROM metric_owners o
                        LEFT JOIN users u ON u.id = o.owner_user_id
                        WHERE o.metric_id = :metric_id
                        """
                    ),
                    {"metric_id": metric_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT o.metric_id, o.owner_user_id, u.email AS owner_email, u.name AS owner_name,
                               o.assigned_by, o.assigned_at
                        FROM metric_owners o
                        LEFT JOIN users u ON u.id = o.owner_user_id
                        """
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set(self, metric_id: str, owner_user_id: str, assigned_by: str | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO metric_owners (metric_id, owner_user_id, assigned_by, assigned_at)
                    VALUES (:metric_id, :owner_user_id, :assigned_by, CURRENT_TIMESTAMP)
                    ON CONFLICT (metric_id) DO UPDATE SET
                        owner_user_id = EXCLUDED.owner_user_id,
                        assigned_by = EXCLUDED.assigned_by,
                        assigned_at = EXCLUDED.assigned_at
                    """
                ),
                {"metric_id": metric_id, "owner_user_id": owner_user_id, "assigned_by": assigned_by},
            )
        return self.get(metric_id)  # type: ignore[return-value]

    def delete(self, metric_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM metric_owners WHERE metric_id = :metric_id"), {"metric_id": metric_id}
            )
        return result.rowcount > 0
