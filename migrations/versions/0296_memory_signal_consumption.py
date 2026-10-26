"""memory signal consumption: mark each session-analysis signal of a consumed capture consumed, linked to its proposal

Revision ID: 0296_memory_signal_consumption
Revises: 0295_sharepoint_freshness
Create Date: 2026-10-14
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0296_memory_signal_consumption"
down_revision: str | Sequence[str] | None = "0295_sharepoint_freshness"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

MARK_CONSUMED = r"""
UPDATE memory_signals s
SET consumed_at = now(),
    consumed_by_proposal_id = (
        SELECT e.proposal_id
        FROM improvement_proposal_evidence e
        JOIN improvement_proposals p ON p.id = e.proposal_id
        WHERE e.source = s.source
          AND e.thread_id = s.thread_id
          AND e.evidence_kind NOT IN ('withdrawal', 'recheck')
          AND p.target_kind = 'memory'
          AND lower(regexp_replace(btrim(e.statement), '\s+', ' ', 'g'))
              = lower(regexp_replace(btrim(s.statement), '\s+', ' ', 'g'))
        ORDER BY p.created_at, p.id
        LIMIT 1
    )
FROM memory_signal_captures c
WHERE s.origin = 'session_analysis'
  AND s.consumed_at IS NULL
  AND c.source = s.source
  AND c.thread_id = s.thread_id
  AND c.prompt_version = s.prompt_version
  AND c.consumed_end IS NOT NULL
  AND (s.conversation_end IS NULL OR c.consumed_end >= s.conversation_end)
"""


def upgrade() -> None:
    marked = op.get_bind().execute(sa.text(MARK_CONSUMED)).rowcount or 0
    logger.info("memory signal consumption: marked %d session-analysis signal(s) consumed", marked)


def downgrade() -> None:
    pass
