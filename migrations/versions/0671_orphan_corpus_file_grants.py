from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0671_orphan_corpus_file_grants"
down_revision: str | Sequence[str] | None = "0670_decision_offers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if not {"resource_grants", "corpus_files"} <= tables:
        return
    bind.execute(
        sa.text(
            "DELETE FROM resource_grants g WHERE g.resource_type = 'corpus_file' "
            "AND NOT EXISTS (SELECT 1 FROM corpus_files f WHERE f.id = g.resource_id)"
        )
    )


def downgrade() -> None:
    pass
