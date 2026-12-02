from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0602_artifact_response_receipts"
down_revision: str | Sequence[str] | None = "0601_artifact_reader_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_response_receipts",
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reader_kind", sa.String(), nullable=False),
        sa.Column("reader_id", sa.String(), nullable=False),
        sa.Column("ref", sa.String(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("page_key", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("fields", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("artifact_id", "reader_kind", "reader_id", "ref", name="pk_artifact_response_receipts"),
        sa.CheckConstraint("reader_kind IN ('g', 'u')", name="ck_artifact_response_receipts_kind"),
        sa.CheckConstraint("version_number > 0", name="ck_artifact_response_receipts_version"),
    )
    op.create_index(
        "ix_artifact_response_receipts_reader",
        "artifact_response_receipts",
        ["reader_kind", "reader_id", "artifact_id", "version_number", "page_key", "created_at"],
    )
    op.create_index("ix_artifact_response_receipts_created", "artifact_response_receipts", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_artifact_response_receipts_created", table_name="artifact_response_receipts")
    op.drop_index("ix_artifact_response_receipts_reader", table_name="artifact_response_receipts")
    op.drop_table("artifact_response_receipts")
