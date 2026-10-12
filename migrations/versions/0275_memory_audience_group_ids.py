"""memory audience group ids: rewrite group:<name> audiences on memory revisions and proposals to group:<id>

Revision ID: 0275_memory_audience_group_ids
Revises: 0272_memory_open_questions
Create Date: 2026-10-12
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0275_memory_audience_group_ids"
down_revision: str | Sequence[str] | None = "0272_memory_open_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

REVISIONS_NAME_TO_ID = """
UPDATE memory_item_revisions r SET audience = 'group:' || g.id
FROM user_groups g
WHERE r.audience = 'group:' || g.name
  AND NOT EXISTS (SELECT 1 FROM user_groups k WHERE 'group:' || k.id = r.audience)
"""

PROPOSALS_NAME_TO_ID = """
UPDATE improvement_proposals p SET payload = jsonb_set(p.payload, '{audience}', to_jsonb('group:' || g.id))
FROM user_groups g
WHERE p.payload->>'audience' = 'group:' || g.name
  AND NOT EXISTS (SELECT 1 FROM user_groups k WHERE 'group:' || k.id = p.payload->>'audience')
"""

UNRESOLVED = """
SELECT audience FROM memory_item_revisions WHERE audience LIKE 'group:%'
UNION
SELECT payload->>'audience' FROM improvement_proposals WHERE payload->>'audience' LIKE 'group:%'
EXCEPT
SELECT 'group:' || id FROM user_groups
ORDER BY 1
"""

REVISIONS_ID_TO_NAME = """
UPDATE memory_item_revisions r SET audience = 'group:' || g.name
FROM user_groups g
WHERE r.audience = 'group:' || g.id
"""

PROPOSALS_ID_TO_NAME = """
UPDATE improvement_proposals p SET payload = jsonb_set(p.payload, '{audience}', to_jsonb('group:' || g.name))
FROM user_groups g
WHERE p.payload->>'audience' = 'group:' || g.id
"""


def upgrade() -> None:
    op.execute(sa.text(REVISIONS_NAME_TO_ID))
    op.execute(sa.text(PROPOSALS_NAME_TO_ID))
    unresolved = op.get_bind().execute(sa.text(UNRESOLVED)).scalars().all()
    if unresolved:
        logger.warning("memory audiences naming no existing group, left unchanged: %s", ", ".join(unresolved))


def downgrade() -> None:
    op.execute(sa.text(REVISIONS_ID_TO_NAME))
    op.execute(sa.text(PROPOSALS_ID_TO_NAME))
