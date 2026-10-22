from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0376_agnes_ops_views"
down_revision: str | Sequence[str] | None = "0375_artifact_auth_headers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LABEL_FUNCTION = """
CREATE FUNCTION agnes_ops_label(v text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
SELECT CASE
    WHEN v IS NULL THEN NULL
    WHEN v ~ '^[A-Za-z0-9_.:/-]{1,64}$' THEN v
    ELSE 'other'
END
$$
"""

WINDOW_FUNCTION = """
CREATE FUNCTION agnes_ops_window_start(p_days integer DEFAULT 90) RETURNS timestamptz
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
SELECT timezone('UTC', date_trunc('day', timezone('UTC', now())) - make_interval(days => p_days - 1))
$$
"""

NOT_PERSONAL = "COALESCE(purpose, '') NOT LIKE 'personal\\_%' ESCAPE '\\'"
ORG_ORIGINS = "('session_analysis', 'explicit_capture', 'external_kb', 'open_question', 'item_report')"
OPEN_STATUSES = "('drafted', 'evaluating', 'unverified', 'verified')"
ORG_PROPOSAL = r"(p.payload->>'scope' = 'all' OR p.payload->>'scope' ~ '^group:[^\s:/]{1,128}$')"
ORG_ITEM = "(i.scope_kind = 'all' OR (i.scope_kind = 'group' AND i.scope_group_id IS NOT NULL))"
SIGNAL_VERSION = (
    "(origin <> 'session_analysis' OR prompt_version = "
    "(SELECT max(v.prompt_version) FROM memory_signals v WHERE v.origin = 'session_analysis' AND v.owner_user_id IS NULL))"
)
LATEST_EVALUATION = """
LEFT JOIN LATERAL (
    SELECT v.status, v.baseline_rate, v.candidate_rate
    FROM memory_check_evaluations v
    WHERE v.proposal_id = p.id
      AND (p.payload->>'statement_edited_at' IS NULL
           OR v.started_at > CAST(p.payload->>'statement_edited_at' AS timestamptz))
    ORDER BY v.started_at DESC, v.id DESC
    LIMIT 1
) ev ON TRUE
"""

VIEWS: tuple[tuple[str, str], ...] = (
    (
        "ops_llm_daily",
        """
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
       CAST(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS double precision) AS p95_ms
FROM llm_calls
WHERE created_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3, 4, 5, 6
""",
    ),
    (
        "ops_sessions_daily",
        """
SELECT CAST((started_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(origin) AS origin,
       agnes_ops_label(primary_model) AS model,
       count(*) AS sessions,
       CAST(sum(user_messages) AS bigint) AS user_messages,
       CAST(sum(tool_calls) AS bigint) AS tool_calls,
       CAST(sum(tool_errors) AS bigint) AS tool_errors,
       CAST(sum(mcp_calls) AS bigint) AS mcp_calls,
       CAST(sum(input_tokens) AS bigint) AS input_tokens,
       CAST(sum(output_tokens) AS bigint) AS output_tokens
FROM usage_session_summary
WHERE started_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3
""",
    ),
    (
        "ops_actions_daily",
        """
SELECT CAST(("timestamp" AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(action) AS action,
       agnes_ops_label(result) AS result,
       agnes_ops_label(client_kind) AS client_kind,
       CASE
           WHEN action NOT LIKE 'mcp.%' THEN NULL
           WHEN resource LIKE 'mcp_tool:%' THEN agnes_ops_label(resource)
           WHEN resource LIKE 'mcp_source:%' THEN 'mcp_source'
       END AS mcp_target,
       count(*) AS n,
       count(DISTINCT a.user_id) FILTER (WHERE u.kind = 'human') AS distinct_users,
       CAST(percentile_cont(0.95) WITHIN GROUP (ORDER BY a.duration_ms) AS double precision) AS p95_ms
FROM audit_log a
LEFT JOIN users u ON u.id = a.user_id
WHERE a."timestamp" >= agnes_ops_window_start()
GROUP BY 1, 2, 3, 4, 5
""",
    ),
    (
        "ops_active_users_daily",
        """
SELECT CAST(("timestamp" AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(client_kind) AS client_kind,
       count(DISTINCT a.user_id) FILTER (WHERE u.kind = 'human') AS active_users,
       count(*) AS n
FROM audit_log a
LEFT JOIN users u ON u.id = a.user_id
WHERE a."timestamp" >= agnes_ops_window_start()
GROUP BY 1, 2
""",
    ),
    (
        "ops_mcp_errors_daily",
        """
SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(event_type) AS event_type,
       agnes_ops_label(tool_name) AS tool_name,
       CASE WHEN source IN ('curated', 'flea', 'builtin', 'server') THEN source ELSE 'other' END AS source,
       count(*) AS n,
       count(*) FILTER (WHERE is_error) AS errors
FROM usage_events
WHERE occurred_at >= agnes_ops_window_start()
  AND event_type <> 'chat.message'
GROUP BY 1, 2, 3, 4
""",
    ),
    (
        "ops_extraction_runs_daily",
        """
SELECT CAST((started_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(status) AS status,
       agnes_ops_label(phase) AS phase,
       count(*) AS runs
FROM extraction_runs
WHERE started_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3
""",
    ),
    (
        "ops_issues_daily",
        """
SELECT CAST((created_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(status) AS status,
       agnes_ops_label(source_surface) AS source_surface,
       agnes_ops_label(external_category) AS external_category,
       count(*) AS n
FROM issue_reports
WHERE created_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3, 4
""",
    ),
    (
        "ops_users_summary",
        """
SELECT (SELECT count(*) FROM users) AS accounts_total,
       count(*) AS persons,
       count(*) FILTER (WHERE COALESCE(u.active, TRUE)) AS active,
       count(*) FILTER (WHERE NOT COALESCE(u.active, TRUE)) AS inactive,
       count(*) FILTER (WHERE EXISTS (
           SELECT 1 FROM user_group_members m
           JOIN user_groups g ON g.id = m.group_id
           WHERE m.user_id = u.id AND g.name = 'Admin'
       )) AS admins,
       count(*) FILTER (WHERE u.created_at >= now() - interval '7 days') AS new_7d,
       count(*) FILTER (WHERE u.created_at >= now() - interval '30 days') AS new_30d,
       count(*) FILTER (WHERE u.last_pull_at >= now() - interval '7 days') AS pulled_7d,
       count(*) FILTER (WHERE EXISTS (
           SELECT 1 FROM user_group_members m
           JOIN resource_grants rg ON rg.group_id = m.group_id AND rg.resource_type = 'data_package'
           WHERE m.user_id = u.id
       )) AS with_data_packages
FROM users u
WHERE u.kind = 'human'
""",
    ),
    (
        "ops_llm_errors_recent",
        f"""
SELECT id,
       created_at,
       agnes_ops_label(workload) AS workload,
       agnes_ops_label(purpose) AS purpose,
       agnes_ops_label(model_requested) AS model,
       agnes_ops_label(error_type) AS error_type,
       http_status,
       latency_ms,
       trace_id,
       span_id,
       job_id
FROM llm_calls
WHERE created_at >= agnes_ops_window_start() AND status <> 'ok' AND {NOT_PERSONAL}
ORDER BY created_at DESC, id
LIMIT 200
""",
    ),
    (
        "ops_llm_calls_recent",
        f"""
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
       job_id
FROM llm_calls
WHERE created_at >= agnes_ops_window_start() AND {NOT_PERSONAL}
ORDER BY created_at DESC, id
LIMIT 2000
""",
    ),
    (
        "ops_audit_errors_recent",
        """
SELECT "timestamp",
       agnes_ops_label(action) AS action,
       agnes_ops_label(result) AS result,
       agnes_ops_label(client_kind) AS client_kind,
       duration_ms,
       correlation_id,
       CASE
           WHEN resource LIKE 'mcp_tool:%' THEN agnes_ops_label(resource)
           WHEN resource LIKE '%:%' THEN agnes_ops_label(split_part(resource, ':', 1))
       END AS resource
FROM audit_log
WHERE "timestamp" >= agnes_ops_window_start() AND (result LIKE 'error%' OR result = 'denied')
ORDER BY "timestamp" DESC, id
LIMIT 200
""",
    ),
    (
        "ops_sessions_recent",
        """
SELECT started_at,
       session_id,
       agnes_ops_label(origin) AS origin,
       agnes_ops_label(primary_model) AS model,
       user_messages,
       tool_calls,
       tool_errors,
       mcp_calls,
       input_tokens,
       output_tokens
FROM usage_session_summary
WHERE started_at >= agnes_ops_window_start()
ORDER BY started_at DESC, session_file
LIMIT 1000
""",
    ),
    (
        "ops_facets_daily",
        """
SELECT CAST((conversation_start AT TIME ZONE 'UTC') AS date) AS day,
       count(*) AS total,
       count(*) FILTER (WHERE task_succeeded) AS succeeded
FROM session_facets
WHERE conversation_start >= agnes_ops_window_start(30) AND NOT is_probe
GROUP BY 1
""",
    ),
    (
        "ops_facets_by_category",
        """
SELECT agnes_ops_label(task_category) AS task_category,
       count(*) AS total,
       count(*) FILTER (WHERE task_succeeded) AS succeeded,
       CAST(COALESCE(sum(total_tokens), 0) AS bigint) AS tokens,
       CAST(COALESCE(sum(total_cost), 0) AS double precision) AS cost,
       CAST(COALESCE(sum(tool_error_count), 0) AS bigint) AS tool_errors
FROM session_facets
WHERE conversation_start >= agnes_ops_window_start(30) AND NOT is_probe
GROUP BY 1
""",
    ),
    (
        "ops_facets_by_failure_type",
        """
SELECT agnes_ops_label(failure_type) AS failure_type,
       count(*) AS total
FROM session_facets
WHERE conversation_start >= agnes_ops_window_start(30)
  AND NOT is_probe
  AND NOT task_succeeded
  AND failure_type IS NOT NULL
  AND failure_type <> ''
GROUP BY 1
""",
    ),
    (
        "ops_facets_by_sentiment",
        """
SELECT agnes_ops_label(user_sentiment) AS user_sentiment,
       count(*) AS total
FROM session_facets
WHERE conversation_start >= agnes_ops_window_start(30) AND NOT is_probe AND turn_count >= 2
GROUP BY 1
""",
    ),
    (
        "ops_facets_by_source",
        """
SELECT agnes_ops_label(source) AS source,
       count(*) AS total,
       count(*) FILTER (WHERE task_succeeded) AS succeeded
FROM session_facets
WHERE conversation_start >= agnes_ops_window_start(30) AND NOT is_probe
GROUP BY 1
""",
    ),
    (
        "ops_signal_counts",
        f"""
SELECT agnes_ops_label(signal_kind) AS signal_kind,
       count(*) AS n
FROM memory_signals
WHERE origin IN {ORG_ORIGINS} AND owner_user_id IS NULL AND {SIGNAL_VERSION}
GROUP BY 1
""",
    ),
    (
        "ops_signals_recent",
        f"""
SELECT id,
       created_at,
       agnes_ops_label(signal_kind) AS signal_kind,
       agnes_ops_label(origin) AS origin,
       agnes_ops_label(source) AS source,
       confirmed_by_user,
       CASE WHEN EXISTS (
           SELECT 1 FROM improvement_proposals p WHERE p.id = consumed_by_proposal_id AND {ORG_PROPOSAL}
       ) THEN consumed_by_proposal_id END AS consumed_by_proposal_id
FROM memory_signals
WHERE origin IN {ORG_ORIGINS} AND owner_user_id IS NULL AND {SIGNAL_VERSION}
ORDER BY created_at DESC, id
LIMIT 200
""",
    ),
    (
        "ops_proposals_recent",
        f"""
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
       ev.candidate_rate
FROM improvement_proposals p
{LATEST_EVALUATION}
WHERE p.target_kind = 'memory' AND {ORG_PROPOSAL}
ORDER BY p.created_at DESC, p.id
LIMIT 200
""",
    ),
    (
        "ops_memory_items_recent",
        f"""
SELECT i.id,
       i.updated_at,
       agnes_ops_label(i.status) AS status,
       i.current_revision AS revision,
       agnes_ops_label(i.provenance) AS provenance,
       agnes_ops_label(i.verification) AS verification,
       i.scope_kind AS scope,
       i.scope_kind AS audience,
       EXISTS (
           SELECT 1 FROM improvement_proposals d
           WHERE d.target_kind = 'memory'
             AND d.status IN {OPEN_STATUSES}
             AND ((d.action = 'resolve_conflict' AND d.target_id = i.id)
                  OR (jsonb_typeof(d.payload->'conflict_item_ids') = 'array'
                      AND d.payload->'conflict_item_ids' @> to_jsonb(i.id)))
       ) AS disputed,
       CASE WHEN EXISTS (
           SELECT 1 FROM improvement_proposals p WHERE p.id = r.proposal_id AND {ORG_PROPOSAL}
       ) THEN r.proposal_id END AS proposal_id
FROM memory_items i
JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = i.current_revision
WHERE {ORG_ITEM}
ORDER BY i.updated_at DESC, i.id
LIMIT 200
""",
    ),
    (
        "ops_memory_checks_active",
        f"""
SELECT c.id,
       c.created_at,
       agnes_ops_label(c.status) AS status,
       agnes_ops_label(c.origin) AS origin,
       c.proposal_id,
       c.item_id,
       c.runs_per_check
FROM memory_checks c
WHERE c.status = 'active'
  AND (c.item_id IS NOT NULL OR c.proposal_id IS NOT NULL)
  AND (c.item_id IS NULL OR EXISTS (SELECT 1 FROM memory_items i WHERE i.id = c.item_id AND {ORG_ITEM}))
  AND (c.proposal_id IS NULL OR EXISTS (
      SELECT 1 FROM improvement_proposals p WHERE p.id = c.proposal_id AND {ORG_PROPOSAL}
  ))
ORDER BY c.created_at, c.id
LIMIT 200
""",
    ),
    (
        "ops_memory_jobs_daily",
        """
SELECT CAST((created_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(kind) AS kind,
       agnes_ops_label(status) AS status,
       count(*) AS runs
FROM jobs
WHERE created_at >= agnes_ops_window_start()
  AND kind IN ('session-facets', 'corporate-memory-improve', 'corporate-memory-check', 'corporate-memory-recheck')
GROUP BY 1, 2, 3
""",
    ),
    (
        "ops_memory_signals_daily",
        f"""
SELECT CAST((created_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(signal_kind) AS signal_kind,
       agnes_ops_label(origin) AS origin,
       count(*) AS n
FROM memory_signals
WHERE created_at >= agnes_ops_window_start() AND origin IN {ORG_ORIGINS} AND owner_user_id IS NULL
GROUP BY 1, 2, 3
""",
    ),
    (
        "ops_memory_judgement_daily",
        f"""
SELECT day,
       agnes_ops_label(signal_kind) AS signal_kind,
       outcome,
       count(DISTINCT id) AS proposals
FROM (
    SELECT p.id,
           e.signal_kind,
           CASE
               WHEN p.status = 'rejected' THEN 'rejected'
               WHEN p.status = 'applied' THEN
                   CASE WHEN COALESCE(jsonb_array_length(CASE WHEN jsonb_typeof(p.payload->'edited_fields') = 'array'
                                                              THEN p.payload->'edited_fields' END), 0) = 0
                        THEN 'approved_as_is' ELSE 'approved_edited' END
               ELSE 'open'
           END AS outcome,
           CAST((CASE WHEN p.status IN ('applied', 'rejected') THEN p.decided_at ELSE p.created_at END
                 AT TIME ZONE 'UTC') AS date) AS day
    FROM improvement_proposals p
    JOIN improvement_proposal_evidence e ON e.proposal_id = p.id
    WHERE p.target_kind = 'memory'
      AND e.evidence_kind = 'signal'
      AND e.signal_kind IS NOT NULL
      AND p.status IN ('applied', 'rejected', 'drafted', 'evaluating', 'unverified', 'verified')
      AND {ORG_PROPOSAL}
) x
WHERE day >= CAST((agnes_ops_window_start() AT TIME ZONE 'UTC') AS date)
GROUP BY 1, 2, 3
""",
    ),
    (
        "ops_memory_proposals_daily",
        f"""
SELECT CAST((p.created_at AT TIME ZONE 'UTC') AS date) AS day,
       count(*) AS proposals_created,
       count(*) FILTER (WHERE p.status IN {OPEN_STATUSES}) AS proposals_open,
       count(*) FILTER (WHERE p.status = 'applied') AS proposals_applied,
       count(*) FILTER (WHERE p.status IN ('applied', 'rejected')) AS proposals_decided,
       count(*) FILTER (WHERE ev.status IN ('verified', 'unverified')) AS proposals_checked,
       count(*) FILTER (WHERE ev.status = 'verified') AS proposals_verified
FROM improvement_proposals p
LEFT JOIN LATERAL (
    SELECT v.status
    FROM memory_check_evaluations v
    WHERE v.proposal_id = p.id
      AND v.trigger <> 'recheck'
      AND v.status IN ('verified', 'unverified')
      AND (p.payload->>'statement_edited_at' IS NULL
           OR v.started_at > CAST(p.payload->>'statement_edited_at' AS timestamptz))
    ORDER BY v.started_at DESC, v.id DESC
    LIMIT 1
) ev ON TRUE
WHERE p.target_kind = 'memory' AND p.created_at >= agnes_ops_window_start() AND {ORG_PROPOSAL}
GROUP BY 1
""",
    ),
    (
        "ops_memory_captures_daily",
        """
SELECT CAST((c.updated_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(c.status) AS status,
       agnes_ops_label(ref.value ->> 'outcome') AS outcome,
       agnes_ops_label(ref.value ->> 'kind') AS ref_kind,
       count(*) AS refs
FROM memory_signal_captures c,
     json_array_elements(CASE WHEN json_typeof(c.knowledge_signals) = 'array'
                              THEN c.knowledge_signals ELSE '[]'::json END) AS ref(value)
WHERE c.prompt_version > 0 AND c.updated_at >= agnes_ops_window_start()
GROUP BY 1, 2, 3, 4
""",
    ),
    (
        "ops_memory_capture_status_daily",
        """
SELECT CAST((updated_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(status) AS status,
       count(*) AS conversations
FROM memory_signal_captures
WHERE prompt_version > 0 AND updated_at >= agnes_ops_window_start()
GROUP BY 1, 2
""",
    ),
    (
        "ops_memory_delivered_daily",
        f"""
SELECT CAST((u.first_seen_at AT TIME ZONE 'UTC') AS date) AS day,
       count(DISTINCT u.item_id) AS items_delivered
FROM memory_item_usage u
JOIN memory_items i ON i.id = u.item_id
WHERE u.kind = 'delivered' AND u.first_seen_at >= agnes_ops_window_start() AND {ORG_ITEM}
GROUP BY 1
""",
    ),
    (
        "ops_memory_health",
        r"""
SELECT (SELECT count(*)
        FROM improvement_proposals p
        WHERE p.target_kind = 'memory'
          AND p.status IN ('drafted', 'evaluating', 'unverified', 'verified')
          AND (p.payload->>'scope' = 'all' OR p.payload->>'scope' ~ '^group:[^\s:/]{1,128}$')
          AND EXISTS (
              SELECT 1 FROM improvement_proposal_evidence e
              WHERE e.proposal_id = p.id AND e.evidence_kind = 'signal' AND e.withdrawn_at IS NULL
                AND NOT EXISTS (
                    SELECT 1 FROM memory_signals s
                    WHERE s.source = e.source AND s.thread_id = e.thread_id AND s.signal_kind = e.signal_kind
                      AND lower(regexp_replace(trim(s.statement), '\s+', ' ', 'g'))
                        = lower(regexp_replace(trim(e.statement), '\s+', ' ', 'g'))
              )
          )) AS unbacked_evidence,
       (SELECT count(*) FROM memory_signals WHERE source = 'keboola_kai_memory' AND owner_user_id IS NULL AND withdrawn_at IS NULL) AS kai_active,
       (SELECT count(*) FROM memory_signals WHERE source = 'keboola_kai_memory' AND owner_user_id IS NULL AND withdrawn_at IS NOT NULL) AS kai_withdrawn
""",
    ),
)


def upgrade() -> None:
    op.execute(LABEL_FUNCTION)
    op.execute(WINDOW_FUNCTION)
    for name, select in VIEWS:
        op.execute(f"CREATE VIEW {name} AS {select}")


def downgrade() -> None:
    for name, _select in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {name}")
    op.execute("DROP FUNCTION IF EXISTS agnes_ops_window_start(integer)")
    op.execute("DROP FUNCTION IF EXISTS agnes_ops_label(text)")
