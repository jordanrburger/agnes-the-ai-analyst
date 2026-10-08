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

    def prune_older_than(self, days: int) -> int:
        """Delete samples older than ``days``. Wired to the daily
        ``retention-prune`` sweep as the ``web_journeys`` trail
        (``retention.web_journeys_days``, default 90)."""
        cutoff = datetime.now(UTC) - timedelta(days=days)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM web_journey_samples WHERE recorded_at < :cutoff"), {"cutoff": cutoff}
            )
        return result.rowcount or 0
