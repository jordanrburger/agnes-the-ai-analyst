"""Postgres repository for ``web_journey_samples`` — client-side web-chat
journey timings (#2951 phase 1).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/web_journeys.py`` DuckDB
sibling: the table landed after the DuckDB app-state backend was frozen, is
registered ``PG``-only in :data:`src.repositories._REGISTRY`, and resolving
it on a DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). Reach it only through
``src.repositories.web_journeys_repo()``, never by instantiating this class.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: The four journeys the client measures (chat.js -> POST /api/telemetry/
#: web-journeys). Kept here, not just in the pydantic model, so a caller of
#: this repo directly (a test, a script) shares the same vocabulary.
JOURNEYS = ("chat_load", "chat_new", "chat_open", "chat_first_token")

#: Below this many samples in a window, a percentile is not a meaningful
#: number — :meth:`WebJourneysPgRepository.summary` still lists the journey
#: (so a low-traffic journey isn't silently invisible) but nulls the
#: percentiles and flags it, mirroring ``admin_usage.py``'s next-actions
#: min-sample handling.
MIN_SAMPLES_FOR_PERCENTILES = 5

EVENT_KINDS = ("pageview", "action", "error", "timing")

_ID_SEGMENT = re.compile(
    r"^(?:\d+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{12,})$"
)


def route_of(path: str) -> str:
    """The page a path belongs to: identifier-like segments become ``:id`` so
    one page with many records counts as one route."""
    clean = path.split("?", 1)[0].split("#", 1)[0]
    parts = [":id" if _ID_SEGMENT.match(seg) else seg for seg in clean.split("/")]
    return "/".join(parts) or "/"


class WebJourneysPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, samples: list[dict[str, Any]]) -> int:
        """Insert ``samples`` (each a dict with journey/duration_ms/long_tasks/
        long_task_ms/layout_shift) in one multi-row statement. Returns the
        count inserted. A no-op (returns 0) on an empty list."""
        if not samples:
            return 0
        rows = [
            {
                "id": str(uuid4()),
                "journey": s["journey"],
                "duration_ms": s["duration_ms"],
                "long_tasks": s.get("long_tasks", 0),
                "long_task_ms": s.get("long_task_ms", 0.0),
                "layout_shift": s.get("layout_shift", 0.0),
            }
            for s in samples
        ]
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO web_journey_samples
                      (id, journey, duration_ms, long_tasks, long_task_ms, layout_shift)
                    VALUES
                      (:id, :journey, :duration_ms, :long_tasks, :long_task_ms, :layout_shift)
                    """
                ),
                rows,
            )
        return len(rows)

    def summary(self, since: datetime) -> list[dict[str, Any]]:
        """Per-journey p50/p75/p95 duration, mean long-task count, p95
        long-task time and p75 layout shift for samples recorded since
        ``since``. One row per journey seen in the window (a journey with no
        samples in the window is omitted, unlike the min-sample case below,
        where the journey *has* samples, just too few to trust a
        percentile)."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT
                          journey,
                          COUNT(*) AS n,
                          percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
                          percentile_cont(0.75) WITHIN GROUP (ORDER BY duration_ms) AS p75_ms,
                          percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms,
                          AVG(long_tasks) AS long_tasks_mean,
                          percentile_cont(0.95) WITHIN GROUP (ORDER BY long_task_ms) AS long_task_ms_p95,
                          percentile_cont(0.75) WITHIN GROUP (ORDER BY layout_shift) AS layout_shift_p75
                        FROM web_journey_samples
                        WHERE recorded_at >= :since
                        GROUP BY journey
                        ORDER BY journey
                        """
                    ),
                    {"since": since},
                )
                .mappings()
                .all()
            )
        out: list[dict[str, Any]] = []
        for r in rows:
            n = int(r["n"])
            low_sample = n < MIN_SAMPLES_FOR_PERCENTILES
            out.append(
                {
                    "journey": r["journey"],
                    "n": n,
                    "p50_ms": None if low_sample else float(r["p50_ms"]),
                    "p75_ms": None if low_sample else float(r["p75_ms"]),
                    "p95_ms": None if low_sample else float(r["p95_ms"]),
                    "long_tasks_mean": None if low_sample else float(r["long_tasks_mean"]),
                    "long_task_ms_p95": None if low_sample else float(r["long_task_ms_p95"]),
                    "layout_shift_p75": None if low_sample else float(r["layout_shift_p75"]),
                    "low_sample": low_sample,
                }
            )
        return out

    def record_events(self, user_id: str | None, events: list[dict[str, Any]]) -> int:
        if not events:
            return 0
        rows = [
            {
                "id": str(uuid4()),
                "user_id": user_id,
                "visit_id": e["visit"],
                "kind": e["kind"],
                "path": e["path"],
                "route": e.get("route") or route_of(e["path"]),
                "name": e.get("name"),
                "detail": e.get("detail"),
                "status": e.get("status"),
                "duration_ms": e.get("duration_ms"),
                "client_event_id": e.get("id"),
            }
            for e in events
        ]
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    INSERT INTO web_events
                      (id, recorded_at, user_id, visit_id, kind, path, route, name, detail, status, duration_ms,
                       client_event_id)
                    VALUES
                      (:id, clock_timestamp(), :user_id, :visit_id, :kind, :path, :route, :name, :detail, :status,
                       :duration_ms, :client_event_id)
                    ON CONFLICT (client_event_id) DO NOTHING
                    """
                ),
                rows,
            )
        return result.rowcount if result.rowcount is not None and result.rowcount >= 0 else len(rows)

    def events_summary(self, since: datetime, limit: int = 20) -> dict[str, list[dict[str, Any]]]:
        """What people did in the browser since ``since``, as five ranked
        lists: pages viewed, pages where a visit ended, errors, actions, and
        page load times."""
        p = {"since": since, "limit": limit}
        queries = {
            "pages": """
                WITH top AS (
                    SELECT route, COUNT(*) AS views, COUNT(DISTINCT user_id) AS users
                      FROM web_events
                     WHERE kind = 'pageview' AND recorded_at >= :since
                     GROUP BY route ORDER BY views DESC, route LIMIT :limit
                ), med AS (
                    SELECT t.route, percentile_cont(0.5) WITHIN GROUP (ORDER BY t.duration_ms) AS median_time_ms
                      FROM web_events t
                     WHERE t.kind = 'timing' AND t.name = 'page_time' AND t.recorded_at >= :since
                       AND t.route IN (SELECT route FROM top)
                     GROUP BY t.route
                )
                SELECT top.route, top.views, top.users, med.median_time_ms
                  FROM top LEFT JOIN med ON med.route = top.route
                 ORDER BY top.views DESC, top.route
            """,
            "exits": """
                SELECT route, COUNT(*) AS visits, COUNT(DISTINCT user_id) AS users FROM (
                    SELECT DISTINCT ON (visit_id) visit_id, route, user_id
                      FROM web_events
                     WHERE kind = 'pageview' AND recorded_at >= :since
                     ORDER BY visit_id, recorded_at DESC, id DESC
                ) last_page
                 GROUP BY route ORDER BY visits DESC, route LIMIT :limit
            """,
            "errors": """
                SELECT name AS kind, detail AS message, status, route,
                       COUNT(*) AS count, COUNT(DISTINCT user_id) AS users, MAX(recorded_at) AS last_seen
                  FROM web_events
                 WHERE kind = 'error' AND recorded_at >= :since
                 GROUP BY name, detail, status, route ORDER BY count DESC, last_seen DESC LIMIT :limit
            """,
            "actions": """
                SELECT route, name AS action, detail AS target,
                       COUNT(*) AS count, COUNT(DISTINCT user_id) AS users
                  FROM web_events
                 WHERE kind = 'action' AND recorded_at >= :since
                 GROUP BY route, name, detail ORDER BY (name = 'rage_click') DESC, count DESC LIMIT :limit
            """,
            "load": """
                SELECT route, COUNT(*) AS n,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS p50_ms,
                       percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms
                  FROM web_events
                 WHERE kind = 'timing' AND name = 'page_load' AND recorded_at >= :since
                 GROUP BY route ORDER BY p95_ms DESC NULLS LAST LIMIT :limit
            """,
        }
        out: dict[str, list[dict[str, Any]]] = {}
        with self._engine.connect() as conn:
            for key, sql in queries.items():
                out[key] = [dict(r) for r in conn.execute(sa.text(sql), p).mappings().all()]
        return out

    def user_timeline(self, user_id: str, since: datetime, limit: int = 200) -> list[dict[str, Any]]:
        """One person's browser events since ``since``, newest first."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT recorded_at, visit_id, kind, path, name, detail, status, duration_ms
                          FROM web_events
                         WHERE user_id = :user_id AND recorded_at >= :since
                         ORDER BY recorded_at DESC, id DESC LIMIT :limit
                        """
                    ),
                    {"user_id": user_id, "since": since, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def delete_events_for_user(self, user_id: str) -> int:
        """Erase one person's browser events."""
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM web_events WHERE user_id = :user_id"), {"user_id": user_id})
        return result.rowcount or 0

    def prune_older_than(self, days: int) -> int:
        """Delete samples older than ``days``. Wired to the daily
        ``retention-prune`` sweep as the ``web_journeys`` trail
        (``retention.web_journeys_days``, default 90)."""
        cutoff = datetime.now(UTC) - timedelta(days=days)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM web_journey_samples WHERE recorded_at < :cutoff"), {"cutoff": cutoff}
            )
            events = conn.execute(sa.text("DELETE FROM web_events WHERE recorded_at < :cutoff"), {"cutoff": cutoff})
        return (result.rowcount or 0) + (events.rowcount or 0)
