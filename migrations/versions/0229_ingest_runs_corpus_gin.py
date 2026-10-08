from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0229_ingest_runs_corpus_gin"
down_revision: str | None = "0228_memory_items_and_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_graph_ingest_runs_corpus_ids_gin"


def upgrade() -> None:
    op.execute(
        sa.text(f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON graph_ingest_runs USING gin (corpus_ids jsonb_path_ops)")
    )


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX_NAME}"))
