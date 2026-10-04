"""Visits and thumbs feedback for opt-in UI previews — Postgres-only (A3)."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLS = "preview_key, user_id, first_seen_at, last_seen_at, visit_days, vote, comment, voted_at"


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _row(r: Any) -> dict[str, Any]:
    return {
        "preview_key": r[0],
        "user_id": r[1],
        "first_seen_at": _iso(r[2]),
        "last_seen_at": _iso(r[3]),
        "visit_days": int(r[4]),
        "vote": r[5],
        "comment": r[6],
        "voted_at": _iso(r[7]),
    }


class UiPreviewFeedbackPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def record_visit(self, key: str, user_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            r = conn.execute(
                sa.text(
                    "INSERT INTO ui_preview_feedback (preview_key, user_id) VALUES (:k, :u) "
                    "ON CONFLICT (preview_key, user_id) DO UPDATE SET "
                    "visit_days = ui_preview_feedback.visit_days + "
                    "CASE WHEN (ui_preview_feedback.last_seen_at AT TIME ZONE 'UTC')::date "
                    "<> (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date THEN 1 ELSE 0 END, "
                    "last_seen_at = CURRENT_TIMESTAMP "
                    f"RETURNING {_COLS}"
                ),
                {"k": key, "u": user_id},
            ).one()
        return _row(r)

    def set_feedback(self, key: str, user_id: str, vote: int, comment: str | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            r = conn.execute(
                sa.text(
                    "INSERT INTO ui_preview_feedback (preview_key, user_id, vote, comment, voted_at) "
                    "VALUES (:k, :u, :v, :c, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (preview_key, user_id) DO UPDATE SET "
                    "vote = EXCLUDED.vote, comment = EXCLUDED.comment, voted_at = CURRENT_TIMESTAMP, "
                    "last_seen_at = CURRENT_TIMESTAMP "
                    f"RETURNING {_COLS}"
                ),
                {"k": key, "u": user_id, "v": vote, "c": comment},
            ).one()
        return _row(r)

    def get(self, key: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(f"SELECT {_COLS} FROM ui_preview_feedback WHERE preview_key = :k AND user_id = :u"),
                {"k": key, "u": user_id},
            ).first()
        return _row(r) if r else None

    def summary(self, key: str, *, limit: int = 200) -> dict[str, Any]:
        with self._engine.connect() as conn:
            agg = conn.execute(
                sa.text(
                    "SELECT COUNT(*), COUNT(*) FILTER (WHERE visit_days > 1), "
                    "COUNT(*) FILTER (WHERE vote = 1), COUNT(*) FILTER (WHERE vote = -1) "
                    "FROM ui_preview_feedback WHERE preview_key = :k"
                ),
                {"k": key},
            ).one()
            rows = conn.execute(
                sa.text(
                    "SELECT f.user_id, COALESCE(NULLIF(u.name, ''), u.email), f.vote, f.comment, f.voted_at "
                    "FROM ui_preview_feedback f LEFT JOIN users u ON u.id = f.user_id "
                    "WHERE f.preview_key = :k AND f.comment IS NOT NULL AND f.comment <> '' "
                    "ORDER BY f.voted_at DESC NULLS LAST, f.user_id LIMIT :lim"
                ),
                {"k": key, "lim": int(limit)},
            ).all()
        return {
            "visitors": int(agg[0]),
            "returning": int(agg[1]),
            "up": int(agg[2]),
            "down": int(agg[3]),
            "comments": [
                {"user_id": r[0], "name": r[1], "vote": r[2], "comment": r[3], "voted_at": _iso(r[4])} for r in rows
            ],
        }
