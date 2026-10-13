"""drop empty analyst session facets: remove facet rows extracted from transcripts that held no conversation

Revision ID: 0281_drop_empty_analyst_facets
Revises: 0280_memory_audience_group_ids
Create Date: 2026-10-13
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0281_drop_empty_analyst_facets"
down_revision: str | Sequence[str] | None = "0280_memory_audience_group_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

COLLECT_EMPTY = """
CREATE TEMPORARY TABLE empty_analyst_facets ON COMMIT DROP AS
SELECT f.source, f.thread_id
FROM session_facets f
WHERE f.source = 'analyst'
  AND f.turn_count = 0
  AND COALESCE(f.last_message_role, '') NOT IN ('user', 'assistant', 'tool')
  AND NOT EXISTS (
    SELECT 1 FROM memory_signals s WHERE s.source = f.source AND s.thread_id = f.thread_id
  )
  AND NOT EXISTS (
    SELECT 1 FROM improvement_proposal_evidence e WHERE e.source = f.source AND e.thread_id = f.thread_id
  )
"""

DELETE_ASSIGNMENTS = """
DELETE FROM session_topic_assignments a
USING empty_analyst_facets t
WHERE a.source = t.source AND a.thread_id = t.thread_id
"""

CLEAR_MEDOIDS = """
UPDATE session_topics m
SET medoid_source = NULL, medoid_thread_id = NULL, provisional_name = NULL
FROM empty_analyst_facets t
WHERE m.medoid_source = t.source AND m.medoid_thread_id = t.thread_id
"""

DELETE_CAPTURES = """
DELETE FROM memory_signal_captures c
USING empty_analyst_facets t
WHERE c.source = t.source AND c.thread_id = t.thread_id
"""

DELETE_FACETS = """
DELETE FROM session_facets f
USING empty_analyst_facets t
WHERE f.source = t.source AND f.thread_id = t.thread_id
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(COLLECT_EMPTY))
    bind.execute(sa.text(DELETE_ASSIGNMENTS))
    bind.execute(sa.text(CLEAR_MEDOIDS))
    bind.execute(sa.text(DELETE_CAPTURES))
    deleted = bind.execute(sa.text(DELETE_FACETS)).rowcount or 0
    bind.execute(sa.text("DROP TABLE empty_analyst_facets"))
    logger.info("drop empty analyst session facets: removed %d row(s)", deleted)


def downgrade() -> None:
    pass
