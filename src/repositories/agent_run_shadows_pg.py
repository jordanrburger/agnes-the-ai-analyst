from __future__ import annotations

import json
from datetime import datetime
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


_SCRUB_PRIVATE = sa.text(
    "UPDATE agent_run_shadows s SET answer = NULL, judge_reasons = NULL, review_verdicts = COALESCE("
    '(SELECT jsonb_agg(v || CAST(\'{"reasons": ""}\' AS JSONB) ORDER BY n) '
    "FROM jsonb_array_elements(s.review_verdicts) WITH ORDINALITY AS e(v, n)), CAST('[]' AS JSONB)) "
    "FROM chat_sessions cs WHERE cs.id = s.session_id "
    "AND (cs.private_since IS NOT NULL OR cs.knowledge_repository_touched_at IS NOT NULL OR EXISTS "
    "(SELECT 1 FROM chat_sessions par WHERE par.id = cs.delegated_from "
    "AND (par.private_since IS NOT NULL OR par.knowledge_repository_touched_at IS NOT NULL))) "
    "AND (cs.id = ANY(:ids) OR cs.delegated_from = ANY(:ids) "
    "OR cs.id IN (SELECT ch.delegated_from FROM chat_sessions ch WHERE ch.id = ANY(:ids))) "
    "AND (s.answer IS NOT NULL OR s.judge_reasons IS NOT NULL OR EXISTS "
    "(SELECT 1 FROM jsonb_array_elements(s.review_verdicts) r WHERE COALESCE(r->>'reasons', '') <> ''))"
)


_SUMMARY = (
    "SELECT arm, reviewer_model, CASE WHEN real_llm_calls <= 2 THEN '1-2' WHEN real_llm_calls <= 5 THEN '3-5' "
    "WHEN real_llm_calls <= 10 THEN '6-10' ELSE '11+' END AS real_model_calls, "
    "COUNT(*) AS runs, COUNT(*) FILTER (WHERE status <> 'completed') AS not_completed, "
    "COUNT(judge_verdict) AS judged, "
    "COUNT(*) FILTER (WHERE judge_verdict = 'same') AS same, "
    "COUNT(*) FILTER (WHERE judge_verdict = 'both_supported') AS both_supported, "
    "COUNT(*) FILTER (WHERE judge_verdict = 'real_better') AS real_better, "
    "COUNT(*) FILTER (WHERE judge_verdict = 'shadow_better') AS shadow_better, "
    "COUNT(*) FILTER (WHERE judge_verdict = 'neither') AS neither, "
    "AVG(real_cost_usd) AS real_usd, AVG(executor_cost_usd + review_cost_usd) AS shadow_usd, "
    "SUM(executor_cost_usd + review_cost_usd + judge_cost_usd) AS spent_usd, "
    "AVG(real_duration_ms) AS real_ms, AVG(duration_ms) AS shadow_ms, "
    "AVG(CAST(revised AS INTEGER)) AS revised_share "
    "FROM agent_run_shadows {where} GROUP BY 1, 2, 3 ORDER BY 1, 2, MIN(real_llm_calls)"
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

    def scrub_private(self, session_ids: list[str]) -> int:
        if not session_ids:
            return 0
        with self._engine.begin() as conn:
            scrubbed = conn.execute(_SCRUB_PRIVATE, {"ids": list(session_ids)})
        return scrubbed.rowcount or 0

    def summary(self, *, since: datetime | None) -> list[dict[str, Any]]:
        where = "WHERE created_at >= :since" if since is not None else ""
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_SUMMARY.format(where=where)), {"since": since}).mappings().all()
        return [dict(row) for row in rows]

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
