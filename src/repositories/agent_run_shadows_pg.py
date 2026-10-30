from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "id",
    "comparison_id",
    "agent_id",
    "session_id",
    "turn_id",
    "job_id",
    "origin",
    "real_model",
    "real_llm_calls",
    "real_tool_calls",
    "real_input_tokens",
    "real_output_tokens",
    "real_cache_read_tokens",
    "real_cache_creation_tokens",
    "real_cost_usd",
    "real_duration_ms",
    "arm",
    "executor_model",
    "reviewer_model",
    "status",
    "stop_reason",
    "llm_calls",
    "tool_calls",
    "write_attempts",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "executor_cost_usd",
    "review_cost_usd",
    "judge_cost_usd",
    "duration_ms",
    "review_duration_ms",
    "reviews",
    "revised",
    "review_verdicts",
    "judge_model",
    "judge_verdict",
    "judge_reasons",
    "answer",
)

_INSERT = sa.text(
    f"INSERT INTO agent_run_shadows ({', '.join(_COLUMNS)}) VALUES ("
    + ", ".join("CAST(:review_verdicts AS JSONB)" if c == "review_verdicts" else f":{c}" for c in _COLUMNS)
    + ")"
)


class AgentRunShadowsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def insert(self, row: dict[str, Any]) -> None:
        params = {column: row.get(column) for column in _COLUMNS}
        params["review_verdicts"] = json.dumps(row.get("review_verdicts") or [], ensure_ascii=False)
        with self._engine.begin() as conn:
            conn.execute(_INSERT, params)

    def delete_for_sessions(self, session_ids: list[str]) -> int:
        if not session_ids:
            return 0
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM agent_run_shadows WHERE session_id = ANY(:ids)"), {"ids": list(session_ids)}
            )
        return deleted.rowcount or 0

    def list_for_turn(self, turn_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM agent_run_shadows WHERE turn_id = :t ORDER BY created_at, id"),
                    {"t": turn_id},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]
