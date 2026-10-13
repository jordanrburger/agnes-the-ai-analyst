from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class PersonalAgentSpendPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def lock_user(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_agent_spend:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def totals(self, conn: Connection, user_id: str, period: str) -> dict[str, Decimal | int]:
        row = (
            conn.execute(
                sa.text(
                    "SELECT "
                    "COALESCE(SUM(actual_usd) FILTER (WHERE state = 'settled'), 0) AS settled, "
                    "COALESCE(SUM(reserved_usd) FILTER (WHERE state IN ('reserved', 'unknown')), 0) AS outstanding, "
                    "COUNT(*) FILTER (WHERE state = 'unknown') AS unknown_count "
                    "FROM personal_agent_spend WHERE user_id = :uid AND period = :period"
                ),
                {"uid": user_id, "period": period},
            )
            .mappings()
            .one()
        )
        return {
            "settled": Decimal(row["settled"]),
            "outstanding": Decimal(row["outstanding"]),
            "unknown_count": int(row["unknown_count"]),
        }

    def insert(
        self,
        conn: Connection,
        *,
        attempt_id: str,
        user_id: str,
        batch_id: str | None,
        period: str,
        model: str,
        reserved_usd: Decimal,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO personal_agent_spend (attempt_id, user_id, batch_id, period, model, reserved_usd) "
                "VALUES (:attempt_id, :user_id, :batch_id, :period, :model, :reserved)"
            ),
            {
                "attempt_id": attempt_id,
                "user_id": user_id,
                "batch_id": batch_id,
                "period": period,
                "model": model,
                "reserved": reserved_usd,
            },
        )

    def get(self, attempt_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agent_spend WHERE attempt_id = :id"), {"id": attempt_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def settle(self, attempt_id: str, actual_usd: Decimal, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_spend SET state = 'settled', actual_usd = :actual, settled_at = :now "
                    "WHERE attempt_id = :id AND state <> 'settled'"
                ),
                {"id": attempt_id, "actual": actual_usd, "now": now},
            )
        return bool(result.rowcount)

    def mark_unknown(self, attempt_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_spend SET state = 'unknown' WHERE attempt_id = :id AND state = 'reserved'"
                ),
                {"id": attempt_id},
            )
        return bool(result.rowcount)

    def mark_stale_reserved_unknown(self, older_than: datetime) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_agent_spend SET state = 'unknown' WHERE state = 'reserved' AND created_at < :older"
                ),
                {"older": older_than},
            )
        return int(result.rowcount or 0)
