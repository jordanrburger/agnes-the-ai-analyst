"""extraction_coverage: one coverage manifest per extracted document, offsets and counts only.

Revision ID: 0536_extraction_coverage
Revises: 0535_artifact_recent_opens
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0536_extraction_coverage"
down_revision: str | Sequence[str] | None = "0535_artifact_recent_opens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "extraction_coverage",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("file_id", sa.String(), sa.ForeignKey("corpus_files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("content_sha256", sa.String(), nullable=False),
        sa.Column("job_id", sa.String(), server_default="", nullable=False),
        sa.Column("chars", sa.Integer(), server_default="0", nullable=False),
        sa.Column("units", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_quoted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_tied", sa.Integer(), server_default="0", nullable=False),
        sa.Column("flagged_units", sa.Integer(), server_default="0", nullable=False),
        sa.Column("flag_counts", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("flags", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("tables", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("parts", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("second_pass", JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.UniqueConstraint("connection_id", "file_id", "content_sha256", "job_id", name="uq_extraction_coverage_key"),
    )
    op.create_index("idx_extraction_coverage_file", "extraction_coverage", ["file_id", "created_at"])
    op.create_index("idx_extraction_coverage_job", "extraction_coverage", ["job_id"])


def downgrade() -> None:
    op.drop_index("idx_extraction_coverage_job", table_name="extraction_coverage")
    op.drop_index("idx_extraction_coverage_file", table_name="extraction_coverage")
    op.drop_table("extraction_coverage")
