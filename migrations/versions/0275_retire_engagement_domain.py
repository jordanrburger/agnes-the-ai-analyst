"""retire the seeded engagement-scoped memory domain where nothing uses it

Revision ID: 0275_retire_engagement_domain
Revises: 0274_agent_memory_client_session
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0275_retire_engagement_domain"
down_revision: str | Sequence[str] | None = "0274_agent_memory_client_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOMAIN_ID = "md_engagement_scoped"


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE memory_domains SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
            WHERE id = :id
              AND deleted_at IS NULL
              AND slug = 'engagement-scoped'
              AND name = 'Engagement-Scoped'
              AND description IS NULL
              AND icon = '🔒'
              AND color = '#fee2e2'
              AND cover_image_url IS NULL
              AND status = 'prod'
              AND NOT EXISTS (SELECT 1 FROM memory_item_domains WHERE domain_id = :id)
              AND NOT EXISTS (SELECT 1 FROM memory_item_revisions WHERE domain_ids ? :id)
              AND NOT EXISTS (SELECT 1 FROM improvement_proposals WHERE payload -> 'domain_ids' ? :id)
              AND NOT EXISTS (SELECT 1 FROM resource_grants WHERE resource_id = :id)
              AND NOT EXISTS (SELECT 1 FROM resource_source_tags WHERE resource_id = :id)
            """
        ).bindparams(id=DOMAIN_ID)
    )


def downgrade() -> None:
    pass
