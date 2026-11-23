from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "d.id, d.app_id, a.slug, d.run_id, d.created_at, d.mode, d.criticality, d.classification, "
    "d.action, d.reason, d.from_size, d.to_size, d.applied, d.signals"
)


class DataAppScalingDecisionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def add(
        self,
        *,
        app_id: str,
        run_id: str,
        mode: str,
        criticality: int,
        classification: str,
        action: str,
        reason: str,
        from_size: str,
        to_size: str | None,
        applied: bool,
        signals: dict[str, Any],
    ) -> str:
        decision_id = uuid.uuid4().hex
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_scaling_decisions "
                    "(id, app_id, run_id, mode, criticality, classification, action, reason, "
                    "from_size, to_size, applied, signals) "
                    "VALUES (:id, :app_id, :run_id, :mode, :criticality, :classification, :action, :reason, "
                    ":from_size, :to_size, :applied, CAST(:signals AS JSONB))"
                ),
                {
                    "id": decision_id,
                    "app_id": app_id,
                    "run_id": run_id,
                    "mode": mode,
                    "criticality": criticality,
                    "classification": classification,
                    "action": action,
                    "reason": reason,
                    "from_size": from_size,
                    "to_size": to_size,
                    "applied": applied,
                    "signals": json.dumps(signals),
                },
            )
        return decision_id

    def update_outcome(self, decision_id: str, *, applied: bool, reason: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE data_app_scaling_decisions SET applied = :applied, reason = :reason WHERE id = :id"),
                {"id": decision_id, "applied": applied, "reason": reason},
            )

    def list(self, *, app_slug: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        clause = "WHERE a.slug = :slug" if app_slug else ""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM data_app_scaling_decisions d "
                    f"JOIN data_apps a ON a.id = d.app_id {clause} "
                    "ORDER BY d.created_at DESC LIMIT :limit"
                ),
                {"slug": app_slug, "limit": max(1, min(int(limit), 500))},
            ).mappings()
            return [dict(r) for r in rows]

    def history_for_app(self, app_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            applied = conn.execute(
                sa.text(
                    "SELECT COUNT(*) FILTER (WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC') AS today, "
                    "EXTRACT(EPOCH FROM (now() - MAX(created_at))) AS since_last "
                    "FROM data_app_scaling_decisions WHERE app_id = :app_id AND applied"
                ),
                {"app_id": app_id},
            ).one()
            recent = conn.execute(
                sa.text(
                    "SELECT classification, action, reason, signals, from_size, to_size FROM data_app_scaling_decisions "
                    "WHERE app_id = :app_id ORDER BY created_at DESC LIMIT 10"
                ),
                {"app_id": app_id},
            ).all()
        streak = 0
        for classification, *_ in recent:
            if classification not in ("memory_pressure", "cpu_pressure"):
                break
            streak += 1
        oversized_streak = 0
        for classification, *_ in recent:
            if classification != "oversized":
                break
            oversized_streak += 1
        last = recent[0] if recent else None
        return {
            "last_action": last[1] if last else None,
            "last_reason": last[2] if last else None,
            "last_from_size": last[4] if last else None,
            "last_to_size": last[5] if last else None,
            "last_signals": (last[3] or {}) if last else {},
            "consecutive_oversized_runs": oversized_streak,
            "resizes_today": int(applied.today or 0),
            "seconds_since_last_resize": float(applied.since_last) if applied.since_last is not None else None,
            "consecutive_pressure_runs": streak,
        }
