"""aggregate-only operations views for the Maintainer ops package

Revision ID: 0376_agnes_ops_views
Revises: 0375_artifact_auth_headers
Create Date: 2026-10-21
"""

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
CREATE FUNCTION agnes_ops_window_start() RETURNS timestamptz
LANGUAGE sql STABLE PARALLEL SAFE
AS $$
SELECT timezone('UTC', date_trunc('day', timezone('UTC', now())) - interval '89 days')
$$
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
)


def upgrade() -> None:
    op.execute(LABEL_FUNCTION)
    op.execute(WINDOW_FUNCTION)
    for name, select in VIEWS:
        op.execute(f"CREATE VIEW {name} AS {select}")


def downgrade() -> None:
    for name, _select in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {name}")
    op.execute("DROP FUNCTION IF EXISTS agnes_ops_window_start()")
    op.execute("DROP FUNCTION IF EXISTS agnes_ops_label(text)")
