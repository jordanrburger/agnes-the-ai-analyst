from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class ArtifactEditorAssistSpendPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def lock_user(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_editor_assist_spend:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def totals(self, conn: Connection, user_id: str, day: date) -> dict[str, Decimal]:
        row = (
            conn.execute(
                sa.text(
                    "SELECT "
                    "COALESCE(SUM(actual_usd) FILTER (WHERE state = 'settled'), 0) AS settled, "
                    "COALESCE(SUM(reserved_usd) FILTER (WHERE state IN ('reserved', 'unknown')), 0) AS outstanding "
                    "FROM artifact_editor_assist_spend WHERE user_id = :uid AND day = :day"
                ),
                {"uid": user_id, "day": day},
            )
            .mappings()
            .one()
        )
        return {"settled": Decimal(row["settled"]), "outstanding": Decimal(row["outstanding"])}

    def in_flight(
        self,
        conn: Connection,
        user_id: str,
        working_copy_id: str,
        window_seconds: float,
        diagram_window_seconds: float,
    ) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT 1 FROM artifact_editor_assist_spend WHERE user_id = :uid AND working_copy_id = :wc "
                "AND state = 'reserved' AND created_at > CURRENT_TIMESTAMP - make_interval(secs => "
                "CASE WHEN action = 'diagram' THEN :long_secs ELSE :secs END) LIMIT 1"
            ),
            {"uid": user_id, "wc": working_copy_id, "secs": window_seconds, "long_secs": diagram_window_seconds},
        ).first()
        return row is not None

    def insert(
        self,
        conn: Connection,
        *,
        attempt_id: str,
        user_id: str,
        working_copy_id: str,
        day: date,
        model: str,
        reserved_usd: Decimal,
        action: str | None = None,
        from_comment: bool | None = None,
        followup: bool | None = None,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_editor_assist_spend "
                "(attempt_id, user_id, working_copy_id, day, model, reserved_usd, action, from_comment, followup) "
                "VALUES (:attempt_id, :user_id, :wc, :day, :model, :reserved, :action, :from_comment, :followup)"
            ),
            {
                "attempt_id": attempt_id,
                "user_id": user_id,
                "wc": working_copy_id,
                "day": day,
                "model": model,
                "reserved": reserved_usd,
                "action": action,
                "from_comment": from_comment,
                "followup": followup,
            },
        )

    def get(self, attempt_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM artifact_editor_assist_spend WHERE attempt_id = :id"),
                    {"id": attempt_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def settle(self, attempt_id: str, actual_usd: Decimal, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifact_editor_assist_spend SET state = 'settled', actual_usd = :actual, "
                    "settled_at = :now WHERE attempt_id = :id AND state = 'reserved'"
                ),
                {"id": attempt_id, "actual": actual_usd, "now": now},
            )
        return bool(result.rowcount)

    def release(self, attempt_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifact_editor_assist_spend SET state = 'released', settled_at = :now "
                    "WHERE attempt_id = :id AND state = 'reserved'"
                ),
                {"id": attempt_id, "now": now},
            )
        return bool(result.rowcount)

    def mark_unknown(self, attempt_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE artifact_editor_assist_spend SET state = 'unknown', settled_at = :now "
                    "WHERE attempt_id = :id AND state = 'reserved'"
                ),
                {"id": attempt_id, "now": now},
            )
        return bool(result.rowcount)

    def mark_proposal(self, conn: Connection, attempt_id: str, now: datetime) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE artifact_editor_assist_spend SET proposal_at = :now "
                "WHERE attempt_id = :id AND proposal_at IS NULL"
            ),
            {"id": attempt_id, "now": now},
        )
        return bool(result.rowcount)

    def proposal_of(
        self, conn: Connection, attempt_id: str, user_id: str, working_copy_id: str
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT action, from_comment, followup, outcome FROM artifact_editor_assist_spend "
                    "WHERE attempt_id = :id AND user_id = :uid AND working_copy_id = :wc "
                    "AND proposal_at IS NOT NULL"
                ),
                {"id": attempt_id, "uid": user_id, "wc": working_copy_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def set_outcome(
        self,
        conn: Connection,
        attempt_id: str,
        user_id: str,
        working_copy_id: str,
        outcome: str,
        now: datetime,
    ) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE artifact_editor_assist_spend SET outcome = :outcome, outcome_at = :now "
                "WHERE attempt_id = :id AND user_id = :uid AND working_copy_id = :wc "
                "AND proposal_at IS NOT NULL AND outcome IS NULL"
            ),
            {"id": attempt_id, "uid": user_id, "wc": working_copy_id, "outcome": outcome, "now": now},
        )
        return bool(result.rowcount)
