"""session_facets.brain_definitions and the ops_brain_use_daily view

Revision ID: 0645_session_facets_brain_use
Revises: 0644_computer_held_profile
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0645_session_facets_brain_use"
down_revision: str | Sequence[str] | None = "0644_computer_held_profile"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = "ops_brain_use_daily"

DEFINITION = """
WITH f AS (
    SELECT CAST((conversation_start AT TIME ZONE 'UTC') AS date) AS day,
           source,
           thread_id,
           brain_definitions,
           task_succeeded
           AND COALESCE(user_sentiment, 'no_reaction') <> 'negative'
           AND COALESCE(user_sentiment, 'no_reaction') <> 'frustrated' AS accepted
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
),
c AS (
    SELECT day, source, kind,
           count(*) FILTER (WHERE applies) AS with_definition,
           count(*) FILTER (WHERE used) AS used,
           count(*) FILTER (WHERE accepted) AS used_and_accepted
    FROM k GROUP BY day, source, kind
)
SELECT n.day, n.source, 'all' AS kind, n.analysed,
       COALESCE(c.with_definition, 0) AS with_definition,
       COALESCE(c.used, 0) AS used,
       COALESCE(c.used_and_accepted, 0) AS used_and_accepted
FROM n LEFT JOIN c ON c.day = n.day AND c.source = n.source AND c.kind = 'all'
UNION ALL
SELECT c.day, c.source, c.kind, n.analysed, c.with_definition, c.used, c.used_and_accepted
FROM c JOIN n ON n.day = c.day AND n.source = c.source
WHERE c.kind <> 'all'
"""


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("brain_definitions", sa.JSON(), nullable=True))
    op.execute(f"CREATE VIEW {VIEW} AS {DEFINITION}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.drop_column("session_facets", "brain_definitions")
