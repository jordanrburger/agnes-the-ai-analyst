"""Corporate memory: remove items the dropped legacy import wrote

Revision ID: 0231_drop_legacy_memory_items
Revises: 0230_ingest_runs_corpus_gin
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0231_drop_legacy_memory_items"
down_revision: str | Sequence[str] | None = "0230_ingest_runs_corpus_gin"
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
