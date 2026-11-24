"""session_facets.brain_definitions and the ops_brain_use_daily view

Revision ID: 0636_session_facets_brain_use
Revises: 0635_session_facets_rule_version
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0636_session_facets_brain_use"
down_revision: str | Sequence[str] | None = "0635_session_facets_rule_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = "ops_brain_use_daily"

DEFINITION = """
WITH f AS (
    SELECT CAST((conversation_start AT TIME ZONE 'UTC') AS date) AS day,
           source,
           thread_id,
           brain_definitions,
           task_succeeded AND COALESCE(user_sentiment, 'no_reaction') NOT IN ('negative', 'frustrated') AS accepted
    FROM session_facets
    WHERE conversation_start >= agnes_ops_window_start(30)
      AND NOT is_probe
      AND correct_refusal IS NOT TRUE
      AND json_typeof(brain_definitions) = 'array'
),
e AS (
    SELECT f.day, f.source, f.thread_id, f.accepted,
           COALESCE(d.value->>'kind', 'other') AS kind,
           COALESCE(d.value->>'answered', 'true') = 'true' AND d.value->>'applies' = 'true' AS applies,
           d.value->>'used' = 'true' AS used,
           d.value->>'used' = 'true' AND COALESCE(d.value->>'problem', 'none') = 'none' AS kept
    FROM f CROSS JOIN LATERAL json_array_elements(f.brain_definitions) AS d(value)
),
k AS (
    SELECT day, source, thread_id, kind,
           bool_or(applies) AS applies, bool_or(applies AND used) AS used,
           bool_or(applies AND kept) AND bool_or(accepted) AS accepted
    FROM e GROUP BY day, source, thread_id, kind
    UNION ALL
    SELECT day, source, thread_id, 'all' AS kind,
           bool_or(applies), bool_or(applies AND used), bool_or(applies AND kept) AND bool_or(accepted)
    FROM e GROUP BY day, source, thread_id
),
n AS (
    SELECT day, source, count(*) AS analysed FROM f GROUP BY day, source
)
SELECT k.day, k.source, k.kind,
       max(n.analysed) AS analysed,
       count(*) FILTER (WHERE k.applies) AS with_definition,
       count(*) FILTER (WHERE k.used) AS used,
       count(*) FILTER (WHERE k.accepted) AS used_and_accepted
FROM k JOIN n ON n.day = k.day AND n.source = k.source
GROUP BY k.day, k.source, k.kind
"""


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("brain_definitions", sa.JSON(), nullable=True))
    op.execute(f"CREATE VIEW {VIEW} AS {DEFINITION}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.drop_column("session_facets", "brain_definitions")
