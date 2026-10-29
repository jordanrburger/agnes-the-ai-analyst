"""Ops export: cache tokens, provider and batch on LLM calls, check cost on proposals, a daily check-cost view

Revision ID: 0434_ops_memory_cost_columns
Revises: 0433_issue_triage
Create Date: 2026-10-29
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0434_ops_memory_cost_columns"
down_revision: str | Sequence[str] | None = "0433_issue_triage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPLACED_VIEWS = ("ops_llm_daily", "ops_llm_calls_recent", "ops_proposals_recent")
NEW_VIEW = "ops_memory_checks_daily"

NOT_PERSONAL = "COALESCE(purpose, '') NOT LIKE 'personal\\_%' ESCAPE '\\'"
ORG_PROPOSAL = r"(p.payload->>'scope' = 'all' OR p.payload->>'scope' ~ '^group:[^\s:/]{1,128}$')"
ORG_ITEM = "(i.scope_kind = 'all' OR (i.scope_kind = 'group' AND i.scope_group_id IS NOT NULL))"

BATCH_MULTIPLIER = (
    "(CASE WHEN jsonb_typeof(priced_as->'batch_multiplier') = 'number' "
    "THEN (priced_as->>'batch_multiplier')::numeric END)"
)

LLM_DAILY = f"""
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
       agnes_ops_label(CASE WHEN count(DISTINCT provider) = 1 THEN min(provider) ELSE 'mixed' END) AS provider,
       count(*) FILTER (WHERE {BATCH_MULTIPLIER} < 1) AS batch_calls,
       CAST(sum(
           CASE WHEN jsonb_typeof(priced_as->'cache_read_per_mtok') = 'number'
                 AND jsonb_typeof(priced_as->'cache_write_per_mtok') = 'number'
                THEN (cache_read_tokens * (priced_as->>'cache_read_per_mtok')::numeric
                      + cache_creation_tokens * (priced_as->>'cache_write_per_mtok')::numeric)
                     / 1000000 * COALESCE({BATCH_MULTIPLIER}, 1)
                ELSE 0 END
       ) AS double precision) AS cache_cost_usd
FROM llm_calls
WHERE created_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3, 4, 5, 6
"""

LLM_CALLS_RECENT = f"""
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
       COALESCE({BATCH_MULTIPLIER} < 1, false) AS batch
FROM llm_calls
WHERE created_at >= agnes_ops_window_start() AND {NOT_PERSONAL}
ORDER BY created_at DESC, id
LIMIT 2000
"""

PROPOSALS_RECENT = f"""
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
       (SELECT CAST(sum(a.cost_usd) AS double precision)
        FROM memory_check_attempts a WHERE a.evaluation_id = ev.id) AS check_cost_usd,
       (SELECT CAST(sum(r.attempts) AS bigint) FROM memory_check_runs r
        WHERE r.evaluation_id = ev.id AND r.role = 'proposal' AND r.arm = 'baseline') AS check_samples_baseline,
       (SELECT CAST(sum(r.attempts) AS bigint) FROM memory_check_runs r
        WHERE r.evaluation_id = ev.id AND r.role = 'proposal' AND r.arm = 'candidate') AS check_samples_candidate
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
WHERE p.target_kind = 'memory' AND {ORG_PROPOSAL}
ORDER BY p.created_at DESC, p.id
LIMIT 200
"""

MEMORY_CHECKS_DAILY = f"""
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
LEFT JOIN LATERAL (
    SELECT sum(a.cost_usd) AS cost FROM memory_check_attempts a WHERE a.evaluation_id = e.id
) c ON TRUE
WHERE e.started_at >= agnes_ops_window_start()
  AND ((p.id IS NOT NULL AND {ORG_PROPOSAL}) OR (i.id IS NOT NULL AND {ORG_ITEM}))
GROUP BY 1, 2, 3
"""

NEW_DEFINITIONS = {
    "ops_llm_daily": LLM_DAILY,
    "ops_llm_calls_recent": LLM_CALLS_RECENT,
    "ops_proposals_recent": PROPOSALS_RECENT,
}


def _previous_definitions() -> dict[str, str]:
    path = Path(__file__).with_name("0379_agnes_ops_views.py")
    spec = importlib.util.spec_from_file_location("agnes_ops_views_0379", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {name: select for name, select in module.VIEWS if name in REPLACED_VIEWS}


def upgrade() -> None:
    for name, select in NEW_DEFINITIONS.items():
        op.execute(f"CREATE OR REPLACE VIEW {name} AS {select}")
    op.execute(f"CREATE VIEW {NEW_VIEW} AS {MEMORY_CHECKS_DAILY}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {NEW_VIEW}")
    for name, select in _previous_definitions().items():
        op.execute(f"DROP VIEW IF EXISTS {name}")
        op.execute(f"CREATE VIEW {name} AS {select}")
