from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0612_artifact_previews"
down_revision: str | Sequence[str] | None = "0611_workflow_live_rerun"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_previews",
        sa.Column("artifact_id", sa.Text(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("lease_token", sa.Text(), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cover_key", sa.Text(), nullable=True),
        sa.Column("cover_sha256", sa.Text(), nullable=True),
        sa.Column("data_generation", sa.Integer(), nullable=True),
        sa.Column("data_mode", sa.Text(), nullable=True),
        sa.Column("data_identity_user_id", sa.Text(), nullable=True),
        sa.Column("public_snapshot_allowed", sa.Boolean(), nullable=True),
        sa.Column("data_tables", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("queries_hash", sa.Text(), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("artifact_id", "version_number"),
    )
    op.create_index("ix_artifact_previews_status_queued", "artifact_previews", ["status", "queued_at"])


def downgrade() -> None:
    op.drop_index("ix_artifact_previews_status_queued", table_name="artifact_previews")
    op.drop_table("artifact_previews")
