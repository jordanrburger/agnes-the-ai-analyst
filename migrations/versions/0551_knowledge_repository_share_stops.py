from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0551_knowledge_repository_share_stops"
down_revision: str | Sequence[str] | None = "0550_sheet_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledge_repository_share_stops",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(),
            sa.ForeignKey(
                "knowledge_repositories.user_id",
                name="fk_knowledge_repository_share_stops_repository",
                ondelete="CASCADE",
            ),
            nullable=False,
        ),
        sa.Column("glob", sa.String(), nullable=False),
        sa.Column("principal", sa.String(), nullable=True),
        sa.Column("surface", sa.String(), nullable=False),
        sa.Column("write_back", sa.String(), nullable=False),
        sa.Column("written_sha", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "write_back IN ('pending', 'written', 'not_mirrored', 'not_requested', 'skipped')",
            name="ck_knowledge_repository_share_stops_write_back",
        ),
    )
    op.create_index(
        "idx_knowledge_repository_share_stops_open",
        "knowledge_repository_share_stops",
        ["user_id"],
        postgresql_where=sa.text("cleared_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_knowledge_repository_share_stops_open", table_name="knowledge_repository_share_stops")
    op.drop_table("knowledge_repository_share_stops")
