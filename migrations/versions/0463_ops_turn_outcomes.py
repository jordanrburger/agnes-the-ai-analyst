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
       t.session_id,
       t.started_at,
       t.ended_at,
       t.exec_state,
       t.outcome,
       t.outcome_reason,
       t.duration_ms,
       c.calls,
       c.failed_calls,
       c.unpriced_calls,
       c.cost_usd
FROM (
    SELECT turn_id,
           chat_id AS session_id,
           created_at AS started_at,
           outcome_at AS ended_at,
           agnes_ops_label(exec_state) AS exec_state,
           agnes_ops_label(outcome) AS outcome,
           agnes_ops_label(outcome_reason) AS outcome_reason,
           CAST(EXTRACT(EPOCH FROM (outcome_at - created_at)) * 1000 AS bigint) AS duration_ms
    FROM chat_turns
    WHERE created_at >= agnes_ops_window_start()
      AND NOT EXISTS (SELECT 1 FROM chat_sessions s WHERE s.id = chat_turns.chat_id AND s.private_since IS NOT NULL)
    ORDER BY created_at DESC, turn_id
    LIMIT 2000
) t
LEFT JOIN LATERAL (
    SELECT count(*) AS calls,
           count(*) FILTER (WHERE status <> 'ok') AS failed_calls,
           count(*) FILTER (WHERE priced_as IS NULL) AS unpriced_calls,
           CAST(COALESCE(sum(cost_usd), 0) AS double precision) AS cost_usd
    FROM llm_calls
    WHERE turn_id = t.turn_id AND {not_personal} AND {not_capture}
) c ON true
""",
        "ops_llm_error_links_recent": f"""
SELECT e.id,
       CASE WHEN e.private THEN NULL ELSE e.turn_id END AS turn_id,
       CASE WHEN e.private THEN NULL ELSE e.session_id END AS session_id,
       s.calls AS calls_same_purpose_in_turn,
       s.ok_after
FROM (
    SELECT id,
           created_at,
           turn_id,
           session_id,
           purpose,
           EXISTS (
               SELECT 1 FROM chat_sessions p WHERE p.id = llm_calls.session_id AND p.private_since IS NOT NULL
           ) AS private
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
) s ON e.turn_id IS NOT NULL AND NOT e.private
""",
    }


def upgrade() -> None:
    for name, select in _definitions().items():
        op.execute(f"CREATE VIEW {name} AS {select}")


def downgrade() -> None:
    for name in VIEWS:
        op.execute(f"DROP VIEW IF EXISTS {name}")
