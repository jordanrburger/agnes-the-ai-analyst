from __future__ import annotations

from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.workflows.errors import WorkflowError, new_id
from src.workflows.fence import Fence, assert_fence
from src.workflows.locks import lock_root


def budget_totals_in(conn: Any, root_run_ids: list[str]) -> dict[str, dict[str, Decimal]]:
    if not root_run_ids:
        return {}
    statement = sa.text(
        "SELECT root_run_id, "
        "COALESCE(SUM(CASE WHEN state = 'settled' THEN COALESCE(actual_usd, reserved_usd) ELSE 0 END), 0) AS settled, "
        "COALESCE(SUM(CASE WHEN state IN ('reserved', 'unknown') THEN reserved_usd ELSE 0 END), 0) AS reserved "
        "FROM workflow_budget_reservations WHERE root_run_id IN :roots GROUP BY root_run_id"
    ).bindparams(sa.bindparam("roots", expanding=True))
    return {
        row[0]: {"settled_usd": Decimal(row[1] or 0), "reserved_usd": Decimal(row[2] or 0)}
        for row in conn.execute(statement, {"roots": list(root_run_ids)})
    }


class WorkflowBudgetPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def reserve(
        self,
        *,
        root_run_id: str,
        run_id: str,
        invocation_id: str | None,
        kind: str,
        bound_usd: Decimal,
        fence: Fence | None = None,
    ) -> str | None:
        reservation_id = new_id("wfb")
        with self._engine.begin() as conn:
            lock_root(conn, root_run_id)
            assert_fence(conn, fence)
            cap = conn.execute(
                sa.text("SELECT budget_cap_usd FROM workflow_runs WHERE id = :root"), {"root": root_run_id}
            ).first()
            if cap is None:
                raise WorkflowError("no such root run")
            if cap[0] is not None:
                committed = self._committed(conn, root_run_id)
                if committed + bound_usd > Decimal(cap[0]):
                    return None
            conn.execute(
                sa.text(
                    "INSERT INTO workflow_budget_reservations (id, root_run_id, run_id, invocation_id, kind, "
                    "reserved_usd) VALUES (:id, :root, :run, :inv, :kind, :bound)"
                ),
                {
                    "id": reservation_id,
                    "root": root_run_id,
                    "run": run_id,
                    "inv": invocation_id,
                    "kind": kind,
                    "bound": bound_usd,
                },
            )
        return reservation_id

    @staticmethod
    def _committed(conn: Any, root_run_id: str) -> Decimal:
        value = conn.execute(
            sa.text(
                "SELECT COALESCE(SUM(CASE WHEN state = 'settled' THEN COALESCE(actual_usd, reserved_usd) "
                "WHEN state IN ('reserved', 'unknown') THEN reserved_usd ELSE 0 END), 0) "
                "FROM workflow_budget_reservations WHERE root_run_id = :root"
            ),
            {"root": root_run_id},
        ).scalar()
        return Decimal(value or 0)

    @staticmethod
    def _lock_for(conn: Any, reservation_id: str) -> None:
        root = conn.execute(
            sa.text("SELECT root_run_id FROM workflow_budget_reservations WHERE id = :id"), {"id": reservation_id}
        ).scalar()
        if root is not None:
            lock_root(conn, root)

    def settle(self, reservation_id: str, actual_usd: Decimal, *, fence: Fence | None = None) -> bool:
        with self._engine.begin() as conn:
            self._lock_for(conn, reservation_id)
            assert_fence(conn, fence)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_budget_reservations SET state = 'settled', actual_usd = :actual, "
                    "settled_at = CURRENT_TIMESTAMP WHERE id = :id AND state IN ('reserved', 'unknown')"
                ),
                {"id": reservation_id, "actual": actual_usd},
            )
        return bool(result.rowcount)

    def mark_unknown(self, reservation_id: str, *, fence: Fence | None = None) -> bool:
        with self._engine.begin() as conn:
            self._lock_for(conn, reservation_id)
            assert_fence(conn, fence)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_budget_reservations SET state = 'unknown' WHERE id = :id AND state = 'reserved'"
                ),
                {"id": reservation_id},
            )
        return bool(result.rowcount)

    def release(self, reservation_id: str, *, fence: Fence | None = None) -> bool:
        with self._engine.begin() as conn:
            self._lock_for(conn, reservation_id)
            assert_fence(conn, fence)
            result = conn.execute(
                sa.text(
                    "UPDATE workflow_budget_reservations SET state = 'released', settled_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND state = 'reserved'"
                ),
                {"id": reservation_id},
            )
        return bool(result.rowcount)

    def committed(self, root_run_id: str) -> Decimal:
        with self._engine.connect() as conn:
            return self._committed(conn, root_run_id)

    def totals(self, root_run_ids: list[str]) -> dict[str, dict[str, Decimal]]:
        with self._engine.connect() as conn:
            return budget_totals_in(conn, root_run_ids)
