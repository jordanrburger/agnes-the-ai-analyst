from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0550_sheet_drafts"
down_revision: str | Sequence[str] | None = "0549_artifact_content_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_sheet_drafts",
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("workbook_xlsx", sa.LargeBinary(), nullable=False),
        sa.Column("workbook_native", sa.LargeBinary(), nullable=False),
        sa.Column("engine_version", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("cell_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("tabs", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("updated_by_user_id", sa.String(), nullable=True),
        sa.Column("updated_by_agent_id", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("published_revision", sa.Integer(), nullable=True),
        sa.Column("published_generation", sa.Integer(), nullable=True),
        sa.Column("published_version", sa.Integer(), nullable=True),
    )
    op.create_table(
        "artifact_sheet_draft_changes",
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("mutation_id", sa.String(), nullable=False),
        sa.Column("diff", sa.LargeBinary(), nullable=False),
        sa.Column("diff_bytes", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("actor_agent_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("artifact_id", "revision", name="pk_artifact_sheet_draft_changes"),
        sa.UniqueConstraint("artifact_id", "mutation_id", name="uq_artifact_sheet_draft_changes_mutation"),
    )


def downgrade() -> None:
    op.drop_table("artifact_sheet_draft_changes")
    op.drop_table("artifact_sheet_drafts")
