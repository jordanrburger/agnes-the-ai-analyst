"""Corporate memory: remove items the dropped legacy import wrote

Revision ID: 0230_drop_legacy_memory_items
Revises: 0229_agent_run_end_facts
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0230_drop_legacy_memory_items"
down_revision: str | Sequence[str] | None = "0229_agent_run_end_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM memory_items AS item WHERE item.provenance = 'legacy' AND NOT EXISTS ("
            "SELECT 1 FROM memory_item_revisions AS revision "
            "WHERE revision.item_id = item.id AND revision.proposal_id IS NOT NULL)"
        )
    )


def downgrade() -> None:
    pass
