"""ops turn outcomes and llm error links

Revision ID: 0463_ops_turn_outcomes
Revises: 0462_agent_settings_versions
Create Date: 2026-11-02
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0463_ops_turn_outcomes"
down_revision: str | Sequence[str] | None = "0462_agent_settings_versions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEWS = ("ops_turn_outcomes_recent", "ops_llm_error_links_recent")


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def _definitions() -> dict[str, str]:
    not_personal = _module("0379_agnes_ops_views").NOT_PERSONAL
    not_capture = _module("0451_standing_capture_telemetry").NOT_CAPTURE
    return {
        "ops_turn_outcomes_recent": f"""
SELECT t.turn_id,
       t.chat_id AS session_id,
       t.created_at AS started_at,
       t.outcome_at AS ended_at,
       agnes_ops_label(t.exec_state) AS exec_state,
       agnes_ops_label(t.outcome) AS outcome,
       agnes_ops_label(t.outcome_reason) AS outcome_reason,
       CAST(EXTRACT(EPOCH FROM (t.outcome_at - t.created_at)) * 1000 AS bigint) AS duration_ms,
       c.calls,
       c.failed_calls,
       c.unpriced_calls,
       c.cost_usd
FROM chat_turns t
LEFT JOIN LATERAL (
    SELECT count(*) AS calls,
           count(*) FILTER (WHERE status <> 'ok') AS failed_calls,
           count(*) FILTER (WHERE priced_as IS NULL) AS unpriced_calls,
           CAST(COALESCE(sum(cost_usd), 0) AS double precision) AS cost_usd
    FROM llm_calls
    WHERE turn_id = t.turn_id AND {not_personal} AND {not_capture}
) c ON true
WHERE t.created_at >= agnes_ops_window_start()
  AND NOT EXISTS (SELECT 1 FROM chat_sessions s WHERE s.id = t.chat_id AND s.private_since IS NOT NULL)
ORDER BY t.created_at DESC, t.turn_id
LIMIT 2000
""",
        "ops_llm_error_links_recent": f"""
SELECT e.id,
       e.turn_id,
       e.session_id,
       CASE WHEN e.turn_id IS NULL THEN NULL ELSE s.calls END AS calls_same_purpose_in_turn,
       CASE WHEN e.turn_id IS NULL THEN NULL ELSE s.ok_after END AS ok_after
FROM (
    SELECT id, created_at, turn_id, session_id, purpose
    FROM llm_calls
    WHERE created_at >= agnes_ops_window_start() AND status <> 'ok' AND {not_personal} AND {not_capture}
    ORDER BY created_at DESC, id
    LIMIT 200
) e
LEFT JOIN LATERAL (
    SELECT count(*) AS calls,
           count(*) FILTER (WHERE r.status = 'ok' AND r.created_at > e.created_at) AS ok_after
    FROM llm_calls r
    WHERE r.turn_id = e.turn_id AND r.purpose IS NOT DISTINCT FROM e.purpose
) s ON true
""",
    }


def upgrade() -> None:
    for name, select in _definitions().items():
        op.execute(f"CREATE VIEW {name} AS {select}")


def downgrade() -> None:
    for name in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {name}")
