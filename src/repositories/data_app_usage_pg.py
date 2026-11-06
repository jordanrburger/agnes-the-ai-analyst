from __future__ import annotations

from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

OPEN_WINDOW_SECONDS = 900
MAX_PATHS_PER_APP = 200
PATH_RETENTION_DAYS = 365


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
                    INSERT INTO data_app_usage_days
                      (app_id, day, user_id, opens, named_opens, last_opened_at, named_last_opened_at)
                    VALUES (:app_id, (now() AT TIME ZONE 'UTC')::date, :user_id, 1, CAST(:named AS INTEGER), now(),
                            CASE WHEN CAST(:named AS INTEGER) = 1 THEN now() END)
                    ON CONFLICT (app_id, day, user_id) DO UPDATE SET
                      opens = data_app_usage_days.opens
                        + CASE WHEN data_app_usage_days.last_opened_at
                                    <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                               THEN 1 ELSE 0 END,
                      named_opens = data_app_usage_days.named_opens
                        + CASE WHEN data_app_usage_days.last_opened_at
                                    <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                               THEN CAST(:named AS INTEGER) ELSE 0 END,
                      named_last_opened_at = CASE WHEN data_app_usage_days.last_opened_at
                                                       <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                                                   AND CAST(:named AS INTEGER) = 1
                                                  THEN now() ELSE data_app_usage_days.named_last_opened_at END,
                      last_opened_at = CASE WHEN data_app_usage_days.last_opened_at
                                                 <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                                            THEN now() ELSE data_app_usage_days.last_opened_at END
                    """
                ),
                {"app_id": app_id, "user_id": user_id, "named": 1 if named else 0, "win": window_s},
            )

    def summary(self, app_id: str, *, since: date, every_open: bool = True) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        SELECT COALESCE(SUM(CASE WHEN :every THEN opens ELSE named_opens END)
                                          FILTER (WHERE day >= :since), 0) AS opens,
                               COUNT(DISTINCT user_id)
                                 FILTER (WHERE day >= :since AND (:every OR named_opens > 0)) AS viewers,
                               MAX(CASE WHEN :every THEN last_opened_at ELSE named_last_opened_at END) AS last_opened_at
                          FROM data_app_usage_days WHERE app_id = :app_id
                        """
                    ),
                    {"app_id": app_id, "since": since, "every": bool(every_open)},
                )
                .mappings()
                .one()
            )
        return {
            "opens": int(row["opens"] or 0),
            "unique_viewers": int(row["viewers"] or 0),
            "last_opened_at": row["last_opened_at"],
        }

    def daily(self, app_id: str, *, since: date, every_open: bool = True) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT day, SUM(CASE WHEN :every THEN opens ELSE named_opens END) AS opens,
                               COUNT(DISTINCT user_id) FILTER (WHERE :every OR named_opens > 0) AS viewers
                          FROM data_app_usage_days
                         WHERE app_id = :app_id AND day >= :since
                         GROUP BY day ORDER BY day
                        """
                    ),
                    {"app_id": app_id, "since": since, "every": bool(every_open)},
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
                        SELECT user_id, SUM(named_opens) AS opens, MAX(named_last_opened_at) AS last_opened_at
                          FROM data_app_usage_days
                         WHERE app_id = :app_id AND day >= :since AND named_opens > 0
                         GROUP BY user_id ORDER BY MAX(named_last_opened_at) DESC LIMIT :lim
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

    def totals(
        self, app_ids: list[str], *, every_open: bool = True, since: date | None = None
    ) -> dict[str, dict[str, Any]]:
        if not app_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT app_id, SUM(CASE WHEN :every THEN opens ELSE named_opens END) AS opens,
                               COUNT(DISTINCT user_id) FILTER (WHERE :every OR named_opens > 0) AS viewers,
                               MAX(CASE WHEN :every THEN last_opened_at ELSE named_last_opened_at END) AS last_opened_at
                          FROM data_app_usage_days
                         WHERE app_id = ANY(:ids) AND (CAST(:since AS DATE) IS NULL OR day >= CAST(:since AS DATE))
                         GROUP BY app_id
                        """
                    ),
                    {"ids": list(app_ids), "every": bool(every_open), "since": since},
                )
                .mappings()
                .all()
            )
        return {
            r["app_id"]: {"opens": int(r["opens"]), "unique": int(r["viewers"]), "last_opened_at": r["last_opened_at"]}
            for r in rows
        }

    def record_path_open(
        self,
        app_id: str,
        user_id: str,
        path: str,
        *,
        named: bool = True,
        window_s: int = OPEN_WINDOW_SECONDS,
        max_paths: int = MAX_PATHS_PER_APP,
    ) -> None:
        with self._engine.begin() as conn:
            known = conn.execute(
                sa.text("SELECT 1 FROM data_app_path_usage_days WHERE app_id = :app_id AND path = :path LIMIT 1"),
                {"app_id": app_id, "path": path},
            ).first()
            if known is None:
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:app_id))"), {"app_id": app_id})
                distinct = conn.execute(
                    sa.text("SELECT COUNT(DISTINCT path) FROM data_app_path_usage_days WHERE app_id = :app_id"),
                    {"app_id": app_id},
                ).scalar_one()
                if int(distinct) >= max_paths:
                    conn.execute(
                        sa.text(
                            """
                            DELETE FROM data_app_path_usage_days
                             WHERE app_id = :app_id AND path = (
                                SELECT path FROM data_app_path_usage_days WHERE app_id = :app_id
                                 GROUP BY path ORDER BY SUM(opens), MAX(last_opened_at), path LIMIT 1)
                            """
                        ),
                        {"app_id": app_id},
                    )
            inserted = conn.execute(
                sa.text(
                    """
                    INSERT INTO data_app_path_usage_days
                      (app_id, day, user_id, path, opens, named_opens, last_opened_at, named_last_opened_at)
                    VALUES (:app_id, (now() AT TIME ZONE 'UTC')::date, :user_id, :path, 1,
                            CAST(:named AS INTEGER), now(),
                            CASE WHEN CAST(:named AS INTEGER) = 1 THEN now() END)
                    ON CONFLICT (app_id, day, user_id, path) DO UPDATE SET
                      opens = data_app_path_usage_days.opens
                        + CASE WHEN data_app_path_usage_days.last_opened_at
                                    <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                               THEN 1 ELSE 0 END,
                      named_opens = data_app_path_usage_days.named_opens
                        + CASE WHEN data_app_path_usage_days.last_opened_at
                                    <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                               THEN CAST(:named AS INTEGER) ELSE 0 END,
                      named_last_opened_at = CASE WHEN data_app_path_usage_days.last_opened_at
                                                       <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                                                   AND CAST(:named AS INTEGER) = 1
                                                  THEN now() ELSE data_app_path_usage_days.named_last_opened_at END,
                      last_opened_at = CASE WHEN data_app_path_usage_days.last_opened_at
                                                 <= now() - make_interval(secs => CAST(:win AS DOUBLE PRECISION))
                                            THEN now() ELSE data_app_path_usage_days.last_opened_at END
                    RETURNING (xmax = 0) AS inserted
                    """
                ),
                {"app_id": app_id, "user_id": user_id, "path": path, "named": 1 if named else 0, "win": window_s},
            ).scalar_one()
            if inserted:
                conn.execute(
                    sa.text(
                        "DELETE FROM data_app_path_usage_days "
                        "WHERE app_id = :app_id AND day < (now() AT TIME ZONE 'UTC')::date - :keep"
                    ),
                    {"app_id": app_id, "keep": PATH_RETENTION_DAYS},
                )

    def paths(self, app_id: str, *, since: date, every_open: bool = True) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT path, SUM(CASE WHEN :every THEN opens ELSE named_opens END) AS opens,
                               COUNT(DISTINCT user_id) FILTER (WHERE :every OR named_opens > 0) AS viewers,
                               MAX(CASE WHEN :every THEN last_opened_at ELSE named_last_opened_at END) AS last_opened_at
                          FROM data_app_path_usage_days
                         WHERE app_id = :app_id AND day >= :since
                         GROUP BY path
                        HAVING SUM(CASE WHEN :every THEN opens ELSE named_opens END) > 0
                         ORDER BY opens DESC, path
                        """
                    ),
                    {"app_id": app_id, "since": since, "every": bool(every_open)},
                )
                .mappings()
                .all()
            )
        return [
            {
                "path": r["path"],
                "opens": int(r["opens"]),
                "unique_viewers": int(r["viewers"]),
                "last_opened_at": r["last_opened_at"],
            }
            for r in rows
        ]
