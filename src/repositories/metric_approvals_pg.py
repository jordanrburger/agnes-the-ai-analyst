from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "id, metric_id, definition_hash, definition, contract, owner_user_id, approved_by, approved_at, "
    "admin_override, max_age_s, revoked_at, revoked_by, revoke_reason"
)


class MetricApprovalsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        *,
        metric_id: str,
        definition_hash: str,
        definition: dict[str, Any],
        contract: dict[str, Any],
        owner_user_id: str | None,
        approved_by: str,
        admin_override: bool,
        max_age_s: int,
    ) -> dict[str, Any]:
        approval_id = uuid4().hex
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO metric_approvals
                      (id, metric_id, definition_hash, definition, contract, owner_user_id,
                       approved_by, approved_at, admin_override, max_age_s)
                    VALUES
                      (:id, :metric_id, :definition_hash, CAST(:definition AS JSONB), CAST(:contract AS JSONB),
                       :owner_user_id, :approved_by, CURRENT_TIMESTAMP, :admin_override, :max_age_s)
                    """
                ),
                {
                    "id": approval_id,
                    "metric_id": metric_id,
                    "definition_hash": definition_hash,
                    "definition": json.dumps(definition),
                    "contract": json.dumps(contract),
                    "owner_user_id": owner_user_id,
                    "approved_by": approved_by,
                    "admin_override": admin_override,
                    "max_age_s": max_age_s,
                },
            )
        return self.get(approval_id)  # type: ignore[return-value]

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM metric_approvals WHERE id = :id"),
                    {"id": approval_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_active(self, metric_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT {_COLUMNS} FROM metric_approvals
                        WHERE metric_id = :metric_id AND revoked_at IS NULL
                        ORDER BY approved_at DESC, id DESC
                        """
                    ),
                    {"metric_id": metric_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_all_active(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT {_COLUMNS} FROM metric_approvals
                        WHERE revoked_at IS NULL
                        ORDER BY approved_at DESC, id DESC
                        """
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def revoke_active(self, metric_id: str, revoked_by: str, reason: str) -> list[str]:
        with self._engine.begin() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    UPDATE metric_approvals
                    SET revoked_at = CURRENT_TIMESTAMP, revoked_by = :revoked_by, revoke_reason = :reason
                    WHERE metric_id = :metric_id AND revoked_at IS NULL
                    RETURNING id
                    """
                ),
                {"metric_id": metric_id, "revoked_by": revoked_by, "reason": reason},
            ).all()
        return [r[0] for r in rows]
