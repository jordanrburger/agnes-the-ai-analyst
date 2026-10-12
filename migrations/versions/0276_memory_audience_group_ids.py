"""memory audience group ids: rewrite group:<name> audiences on memory revisions and proposals to group:<id>

Revision ID: 0276_memory_audience_group_ids
Revises: 0274_agent_memory_client_session
Create Date: 2026-10-12
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0276_memory_audience_group_ids"
down_revision: str | Sequence[str] | None = "0274_agent_memory_client_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

REVISIONS_NAME_TO_ID = """
UPDATE memory_item_revisions r SET audience = 'group:' || g.id
FROM user_groups g
WHERE r.audience = 'group:' || g.name
"""

PROPOSALS_NAME_TO_ID = """
UPDATE improvement_proposals p SET payload = jsonb_set(p.payload, '{audience}', to_jsonb('group:' || g.id))
FROM user_groups g
WHERE p.payload->>'audience' = 'group:' || g.name
"""

AMBIGUOUS = """
SELECT DISTINCT a.audience FROM (
  SELECT audience FROM memory_item_revisions
  UNION
  SELECT payload->>'audience' FROM improvement_proposals
) a
JOIN user_groups named ON a.audience = 'group:' || named.name
JOIN user_groups keyed ON a.audience = 'group:' || keyed.id AND keyed.id <> named.id
ORDER BY 1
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
    ambiguous = op.get_bind().execute(sa.text(AMBIGUOUS)).scalars().all()
    if ambiguous:
        logger.warning(
            "memory audiences matching one group's name and another group's id, kept on the named group: %s",
            ", ".join(ambiguous),
        )
    op.execute(sa.text(REVISIONS_NAME_TO_ID))
    op.execute(sa.text(PROPOSALS_NAME_TO_ID))
    unresolved = op.get_bind().execute(sa.text(UNRESOLVED)).scalars().all()
    if unresolved:
        logger.warning("memory audiences naming no existing group, left unchanged: %s", ", ".join(unresolved))


def downgrade() -> None:
    op.execute(sa.text(REVISIONS_ID_TO_NAME))
    op.execute(sa.text(PROPOSALS_ID_TO_NAME))
