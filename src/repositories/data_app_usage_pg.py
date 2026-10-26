from __future__ import annotations

from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

OPEN_WINDOW_SECONDS = 900


class DataAppUsagePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def record_open(
        self, app_id: str, user_id: str, *, named: bool = True, window_s: int = OPEN_WINDOW_SECONDS
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO data_app_usage_days (app_id, day, user_id, opens, named_opens, last_opened_at)
                    VALUES (:app_id, (now() AT TIME ZONE 'UTC')::date, :user_id, 1, CAST(:named AS INTEGER), now())
                    ON CONFLICT (app_id, day, user_id) DO UPDATE SET
                      opens = data_app_usage_days.opens
                        + CASE WHEN data_app_usage_days.last_opened_at
                                    <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                               THEN 1 ELSE 0 END,
                      named_opens = data_app_usage_days.named_opens
                        + CASE WHEN data_app_usage_days.last_opened_at
                                    <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                               THEN CAST(:named AS INTEGER) ELSE 0 END,
                      last_opened_at = CASE WHEN data_app_usage_days.last_opened_at
                                                 <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                                            THEN now() ELSE data_app_usage_days.last_opened_at END
                    """
                ),
                {"app_id": app_id, "user_id": user_id, "named": 1 if named else 0, "win": window_s},
            )

    def summary(self, app_id: str, *, since: date) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        SELECT COALESCE(SUM(opens) FILTER (WHERE day >= :since), 0) AS opens,
                               COUNT(DISTINCT user_id) FILTER (WHERE day >= :since) AS viewers,
                               MAX(last_opened_at) AS last_opened_at
                          FROM data_app_usage_days WHERE app_id = :app_id
                        """
                    ),
                    {"app_id": app_id, "since": since},
                )
                .mappings()
                .one()
            )
        return {
            "opens": int(row["opens"] or 0),
            "unique_viewers": int(row["viewers"] or 0),
            "last_opened_at": row["last_opened_at"],
        }

    def daily(self, app_id: str, *, since: date) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT day, SUM(opens) AS opens, COUNT(DISTINCT user_id) AS viewers
                          FROM data_app_usage_days
                         WHERE app_id = :app_id AND day >= :since
                         GROUP BY day ORDER BY day
                        """
                    ),
                    {"app_id": app_id, "since": since},
                )
                .mappings()
                .all()
            )
        return [{"day": r["day"], "opens": int(r["opens"]), "unique_viewers": int(r["viewers"])} for r in rows]

    def viewers(self, app_id: str, *, since: date, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT user_id, SUM(named_opens) AS opens, MAX(last_opened_at) AS last_opened_at
                          FROM data_app_usage_days
                         WHERE app_id = :app_id AND day >= :since AND named_opens > 0
                         GROUP BY user_id ORDER BY MAX(last_opened_at) DESC LIMIT :lim
                        """
                    ),
                    {"app_id": app_id, "since": since, "lim": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [
            {"user_id": r["user_id"], "opens": int(r["opens"]), "last_opened_at": r["last_opened_at"]} for r in rows
        ]

    def totals(self, app_ids: list[str]) -> dict[str, dict[str, int]]:
        if not app_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT app_id, SUM(opens) AS opens, COUNT(DISTINCT user_id) AS viewers
                          FROM data_app_usage_days WHERE app_id = ANY(:ids) GROUP BY app_id
                        """
                    ),
                    {"ids": list(app_ids)},
                )
                .mappings()
                .all()
            )
        return {r["app_id"]: {"opens": int(r["opens"]), "unique": int(r["viewers"])} for r in rows}
