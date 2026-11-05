from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0481_artifact_page_metadata"
down_revision: str | None = "0480_artifact_page_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_page_versions ADD COLUMN IF NOT EXISTS summary text")
    op.execute("ALTER TABLE artifact_page_versions ADD COLUMN IF NOT EXISTS keywords jsonb")
    op.execute("ALTER TABLE artifact_page_versions ADD COLUMN IF NOT EXISTS summary_source text")


def downgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT page_id, number FROM artifact_page_versions "
            "WHERE summary IS NOT NULL OR keywords IS NOT NULL OR summary_source IS NOT NULL "
            "ORDER BY page_id, number LIMIT 20"
        )
    ).all()
    if rows:
        named = ", ".join(f"{page}:v{number}" for page, number in rows)
        raise RuntimeError(
            f"cannot downgrade 0481_artifact_page_metadata: page revisions carry a summary or keywords ({named})"
        )
    op.execute("ALTER TABLE artifact_page_versions DROP COLUMN IF EXISTS summary_source")
    op.execute("ALTER TABLE artifact_page_versions DROP COLUMN IF EXISTS keywords")
    op.execute("ALTER TABLE artifact_page_versions DROP COLUMN IF EXISTS summary")
