from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0183_artifact_search_reindex"
down_revision: str | None = "0182_artifact_search_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("UPDATE artifact_search_index SET indexed_at = 'epoch'::timestamptz"))


def downgrade() -> None:
    pass
