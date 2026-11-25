from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0543_ops_turn_outcome_usage"
down_revision: str | Sequence[str] | None = "0542_computer_teach"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = "ops_turn_outcomes_recent"


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def _definition() -> str:
    not_personal = _module("0379_agnes_ops_views").NOT_PERSONAL
    not_capture = _module("0451_standing_capture_telemetry").NOT_CAPTURE
    return f"""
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
       c.cost_usd,
       c.model,
       c.input_tokens,
       c.output_tokens,
       c.cache_read_tokens,
       c.cache_creation_tokens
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
           CAST(COALESCE(sum(cost_usd), 0) AS double precision) AS cost_usd,
           agnes_ops_label(
               CASE WHEN min(model_requested) = max(model_requested) THEN min(model_requested) ELSE 'mixed' END
           ) AS model,
           CAST(COALESCE(sum(input_tokens), 0) AS bigint) AS input_tokens,
           CAST(COALESCE(sum(output_tokens), 0) AS bigint) AS output_tokens,
           CAST(COALESCE(sum(cache_read_tokens), 0) AS bigint) AS cache_read_tokens,
           CAST(COALESCE(sum(cache_creation_tokens), 0) AS bigint) AS cache_creation_tokens
    FROM llm_calls
    WHERE turn_id = t.turn_id AND {not_personal} AND {not_capture}
) c ON true
"""


def upgrade() -> None:
    op.execute(f"CREATE OR REPLACE VIEW {VIEW} AS {_definition()}")


def downgrade() -> None:
    previous = _module("0464_ops_turn_outcomes")._definitions()[VIEW]
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.execute(f"CREATE VIEW {VIEW} AS {previous}")
