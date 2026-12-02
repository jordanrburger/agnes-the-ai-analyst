from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "source",
    "thread_id",
    "turn_index",
    "user_id",
    "decided_at",
    "score",
    "cutoff",
    "catch_target",
    "flagged",
    "skipped_reason",
    "head_version",
    "model",
    "language",
    "latency_ms",
    "job_id",
)
_INSERT = (
    f"INSERT INTO fast_path_decisions ({', '.join(_COLUMNS)}) "
    f"VALUES ({', '.join(':' + c for c in _COLUMNS)}) "
    "ON CONFLICT (source, thread_id, turn_index) DO NOTHING"
)
_KEY = "source = :source AND thread_id = :thread_id AND turn_index = :turn_index"
COVERED = "covered"


class FastPathDecisionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def last_turn_index(self, *, source: str, thread_id: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT max(turn_index) FROM fast_path_decisions WHERE source = :source AND thread_id = :thread_id"
                ),
                {"source": source, "thread_id": thread_id},
            ).scalar()
        return -1 if value is None else int(value)

    def record(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        with self._engine.begin() as conn:
            conn.execute(sa.text(_INSERT), [{c: row.get(c) for c in _COLUMNS} for row in rows])

    def mark_analysed(
        self,
        *,
        source: str,
        thread_id: str,
        turn_index: int,
        at: datetime,
        status: str,
        signals: list[dict[str, Any]],
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE fast_path_decisions SET analysed_at = :at, analysis_status = :status, "
                    f"fast_signals = CAST(:signals AS jsonb) WHERE {_KEY}"
                ),
                {
                    "source": source,
                    "thread_id": thread_id,
                    "turn_index": turn_index,
                    "at": at,
                    "status": status,
                    "signals": json.dumps(signals),
                },
            )
            conn.execute(
                sa.text(
                    "UPDATE fast_path_decisions SET analysed_at = :at, analysis_status = :covered "
                    "WHERE source = :source AND thread_id = :thread_id AND turn_index < :turn_index "
                    "AND flagged AND analysed_at IS NULL"
                ),
                {"source": source, "thread_id": thread_id, "turn_index": turn_index, "at": at, "covered": COVERED},
            )

    def mark_improved(
        self, *, source: str, thread_id: str, turn_index: int, at: datetime, proposal_ids: list[str]
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"UPDATE fast_path_decisions SET improved_at = :at, proposal_ids = CAST(:ids AS jsonb) WHERE {_KEY}"
                ),
                {
                    "source": source,
                    "thread_id": thread_id,
                    "turn_index": turn_index,
                    "at": at,
                    "ids": json.dumps(proposal_ids),
                },
            )

    def pending_flag(self, *, source: str, thread_id: str) -> int | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT max(turn_index) FROM fast_path_decisions WHERE source = :source "
                    "AND thread_id = :thread_id AND flagged AND analysed_at IS NULL"
                ),
                {"source": source, "thread_id": thread_id},
            ).scalar()
        return None if value is None else int(value)

    def delete_threads(self, keys: Sequence[tuple[str, str]]) -> int:
        if not keys:
            return 0
        with self._engine.begin() as conn:
            return sum(
                conn.execute(
                    sa.text("DELETE FROM fast_path_decisions WHERE source = :source AND thread_id = :thread_id"),
                    {"source": source, "thread_id": thread_id},
                ).rowcount
                for source, thread_id in keys
            )

    def delete_for_user(self, user_id: str) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text("DELETE FROM fast_path_decisions WHERE user_id = :user_id"), {"user_id": user_id}
            ).rowcount

    def since(self, since: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM fast_path_decisions WHERE decided_at >= :since ORDER BY decided_at"),
                {"since": since},
            ).mappings()
            return [dict(row) for row in rows]
