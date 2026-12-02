from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0576_sharepoint_facts_docs"
down_revision: str | Sequence[str] | None = "0575_artifact_open_as"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sharepoint_facts_docs",
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("doc_key", sa.String(), nullable=False),
        sa.Column("entry", JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("connection_id", "doc_key"),
    )
    op.create_index("ix_sharepoint_facts_docs_doc_key", "sharepoint_facts_docs", ["doc_key"])
    op.execute(
        "CREATE OR REPLACE VIEW agnes_debug.sharepoint_facts_docs AS "
        "SELECT connection_id, entry ->> 'status' AS status, count(*) AS docs, max(updated_at) AS newest_update "
        "FROM public.sharepoint_facts_docs GROUP BY connection_id, entry ->> 'status'"
    )
    op.execute(
        "DO $do$ BEGIN GRANT SELECT ON agnes_debug.sharepoint_facts_docs TO agnes_debug_ro; "
        "EXCEPTION WHEN undefined_object OR insufficient_privilege THEN NULL; END $do$"
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS agnes_debug.sharepoint_facts_docs")
    op.drop_table("sharepoint_facts_docs")
