from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0471_ops_turn_outcomes_daily"
down_revision: str | Sequence[str] | None = "0470_issue_comment_author_team"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = "ops_turn_outcomes_daily"


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def _definition() -> str:
    not_personal = _module("0379_agnes_ops_views").NOT_PERSONAL
    not_capture = _module("0451_standing_capture_telemetry").NOT_CAPTURE
    return f"""
SELECT CAST((t.created_at AT TIME ZONE 'UTC') AS date) AS day,
       agnes_ops_label(t.outcome) AS outcome,
       agnes_ops_label(t.outcome_reason) AS outcome_reason,
       count(*) AS turns,
       count(*) FILTER (WHERE c.failed_calls > 0) AS turns_with_failed_calls,
       CAST(COALESCE(sum(c.calls), 0) AS bigint) AS calls,
       CAST(COALESCE(sum(c.failed_calls), 0) AS bigint) AS failed_calls,
       CAST(COALESCE(sum(c.unpriced_calls), 0) AS bigint) AS unpriced_calls,
       CAST(COALESCE(sum(c.cost_usd), 0) AS double precision) AS cost_usd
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
GROUP BY 1, 2, 3
"""


def upgrade() -> None:
    op.execute(f"CREATE VIEW {VIEW} AS {_definition()}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
