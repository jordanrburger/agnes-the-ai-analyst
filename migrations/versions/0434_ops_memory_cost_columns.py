"""Ops export: cache tokens, provider and batch on LLM calls, check cost on proposals, a daily check-cost view

Revision ID: 0434_ops_memory_cost_columns
Revises: 0433_issue_triage
Create Date: 2026-10-29
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0434_ops_memory_cost_columns"
down_revision: str | Sequence[str] | None = "0433_issue_triage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_VIEW = "ops_memory_checks_daily"


def _views_0379() -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision("0379_agnes_ops_views").module


def _priced_rate(key: str) -> str:
    return f"(CASE WHEN jsonb_typeof(priced_as->'{key}') = 'number' THEN (priced_as->>'{key}')::numeric END)"


def _definitions(base: ModuleType) -> dict[str, str]:
    batch = "(SELECT COALESCE(" + _priced_rate("batch_multiplier") + ", 1) AS multiplier) b"
    attempt_costs = "(SELECT evaluation_id, sum(cost_usd) AS cost FROM memory_check_attempts GROUP BY evaluation_id) c"
    return {
        "ops_llm_daily": f"""
SELECT CAST((created_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(workload) AS workload,
       agnes_ops_label(
           CASE WHEN purpose LIKE 'personal\\_%' ESCAPE '\\'
                THEN 'personal_memory' ELSE purpose END
       ) AS purpose,
       agnes_ops_label(model_requested) AS model,
       agnes_ops_label(status) AS status,
       agnes_ops_label(error_type) AS error_type,
       count(*) AS calls,
       CAST(sum(input_tokens) AS bigint) AS input_tokens,
       CAST(sum(output_tokens) AS bigint) AS output_tokens,
       CAST(sum(cost_usd) AS double precision) AS cost_usd,
       CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS double precision) AS p50_ms,
       CAST(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS double precision) AS p95_ms,
       CAST(sum(cache_read_tokens) AS bigint) AS cache_read_tokens,
       CAST(sum(cache_creation_tokens) AS bigint) AS cache_creation_tokens,
       agnes_ops_label(CASE WHEN min(provider) = max(provider) THEN min(provider) ELSE 'mixed' END) AS provider,
       count(*) FILTER (WHERE b.multiplier < 1) AS batch_calls,
       CAST(sum(
           (cache_read_tokens * COALESCE({_priced_rate("cache_read_per_mtok")}, 0)
            + cache_creation_tokens * COALESCE({_priced_rate("cache_write_per_mtok")}, 0))
           / 1000000 * b.multiplier
       ) AS double precision) AS cache_cost_usd
FROM llm_calls
CROSS JOIN LATERAL {batch}
WHERE created_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3, 4, 5, 6
""",
        "ops_llm_calls_recent": f"""
SELECT id,
       created_at,
       agnes_ops_label(workload) AS workload,
       agnes_ops_label(purpose) AS purpose,
       agnes_ops_label(model_requested) AS model,
       agnes_ops_label(status) AS status,
       agnes_ops_label(error_type) AS error_type,
       latency_ms,
       CAST(cost_usd AS double precision) AS cost_usd,
       input_tokens,
       output_tokens,
       trace_id,
       span_id,
       turn_id,
       session_id,
       job_id,
       cache_read_tokens,
       cache_creation_tokens,
       agnes_ops_label(provider) AS provider,
       b.multiplier < 1 AS batch
FROM llm_calls
CROSS JOIN LATERAL {batch}
WHERE created_at >= agnes_ops_window_start() AND {base.NOT_PERSONAL}
ORDER BY created_at DESC, id
LIMIT 2000
""",
        "ops_proposals_recent": f"""
SELECT p.id,
       p.created_at,
       agnes_ops_label(p.status) AS status,
       agnes_ops_label(p.action) AS action,
       agnes_ops_label(p.target_kind) AS target_kind,
       CASE WHEN p.payload->>'scope' = 'all' THEN 'all' ELSE 'group' END AS scope,
       CASE WHEN p.payload->>'scope' = 'all' THEN 'all' ELSE 'group' END AS audience,
       agnes_ops_label(p.policy_decision) AS policy_decision,
       p.support_distinct_users,
       (SELECT count(*) FROM improvement_proposal_evidence e
        WHERE e.proposal_id = p.id AND e.withdrawn_at IS NULL AND e.evidence_kind <> 'withdrawal') AS evidence_count,
       p.decided_at,
       agnes_ops_label(ev.status) AS check_status,
       ev.baseline_rate,
       ev.candidate_rate,
       (SELECT count(*) FROM memory_check_evaluations x WHERE x.proposal_id = p.id) AS check_evaluations,
       ev.runs_per_arm AS check_runs_per_arm,
       ev.attempt_count AS check_attempts,
       CAST(c.cost AS double precision) AS check_cost_usd,
       CAST(s.baseline AS bigint) AS check_samples_baseline,
       CAST(s.candidate AS bigint) AS check_samples_candidate
FROM improvement_proposals p
LEFT JOIN LATERAL (
    SELECT v.id, v.status, v.baseline_rate, v.candidate_rate, v.runs_per_arm, v.attempt_count
    FROM memory_check_evaluations v
    WHERE v.proposal_id = p.id
      AND (p.payload->>'statement_edited_at' IS NULL
           OR v.started_at > CAST(p.payload->>'statement_edited_at' AS timestamptz))
    ORDER BY v.started_at DESC, v.id DESC
    LIMIT 1
) ev ON TRUE
LEFT JOIN {attempt_costs} ON c.evaluation_id = ev.id
LEFT JOIN LATERAL (
    SELECT sum(r.attempts) FILTER (WHERE r.arm = 'baseline') AS baseline,
           sum(r.attempts) FILTER (WHERE r.arm = 'candidate') AS candidate
    FROM memory_check_runs r
    WHERE r.evaluation_id = ev.id AND r.role = 'proposal'
) s ON TRUE
WHERE p.target_kind = 'memory' AND {base.ORG_PROPOSAL}
ORDER BY p.created_at DESC, p.id
LIMIT 200
""",
        NEW_VIEW: f"""
SELECT CAST((e.started_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(e.trigger) AS trigger_kind,
       agnes_ops_label(e.status) AS status,
       count(*) AS evaluations,
       count(*) FILTER (WHERE e.baseline_rate = 0 AND e.candidate_rate = 0) AS no_signal,
       CAST(sum(e.attempt_count) AS bigint) AS attempts,
       CAST(sum(c.cost) AS double precision) AS cost_usd
FROM memory_check_evaluations e
LEFT JOIN improvement_proposals p ON p.id = e.proposal_id
LEFT JOIN memory_items i ON i.id = e.item_id
LEFT JOIN {attempt_costs} ON c.evaluation_id = e.id
WHERE e.started_at >= agnes_ops_window_start()
  AND ({base.ORG_PROPOSAL} OR {base.ORG_ITEM})
GROUP BY 1, 2, 3
""",
    }


def upgrade() -> None:
    for name, select in _definitions(_views_0379()).items():
        if name == NEW_VIEW:
            op.execute(f"CREATE VIEW {name} AS {select}")
        else:
            op.execute(f"CREATE OR REPLACE VIEW {name} AS {select}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {NEW_VIEW}")
    replaced = {name for name in _definitions(_views_0379()) if name != NEW_VIEW}
    for name, select in _views_0379().VIEWS:
        if name in replaced:
            op.execute(f"DROP VIEW IF EXISTS {name}")
            op.execute(f"CREATE VIEW {name} AS {select}")
