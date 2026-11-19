from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0599_artifact_reader_drafts"
down_revision: str | Sequence[str] | None = "0598_session_classification_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_reader_drafts",
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("page_key", sa.String(), nullable=False),
        sa.Column("reader_kind", sa.String(), nullable=False),
        sa.Column("reader_id", sa.String(), nullable=False),
        sa.Column("fields", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint(
            "artifact_id", "version_number", "page_key", "reader_kind", "reader_id", name="pk_artifact_reader_drafts"
        ),
        sa.CheckConstraint("reader_kind IN ('g', 'u')", name="ck_artifact_reader_drafts_kind"),
        sa.CheckConstraint("version_number > 0", name="ck_artifact_reader_drafts_version"),
    )
    op.create_index(
        "ix_artifact_reader_drafts_reader", "artifact_reader_drafts", ["reader_kind", "reader_id", "artifact_id"]
    )
    op.create_index("ix_artifact_reader_drafts_updated", "artifact_reader_drafts", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_artifact_reader_drafts_updated", table_name="artifact_reader_drafts")
    op.drop_index("ix_artifact_reader_drafts_reader", table_name="artifact_reader_drafts")
    op.drop_table("artifact_reader_drafts")
