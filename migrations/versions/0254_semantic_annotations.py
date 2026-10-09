"""semantic_annotations: Agnes-side caveats and corrections to source-owned semantic models

Revision ID: 0254_semantic_annotations
Revises: 0253_drop_memory_mining_consent
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0254_semantic_annotations"
down_revision: str | Sequence[str] | None = "0253_drop_memory_mining_consent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "semantic_annotations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("model_source", sa.String(), nullable=False),
        sa.Column("model_source_ref", sa.String(), nullable=True),
        sa.Column("model_slug", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("upstream_id", sa.String(), nullable=True),
        sa.Column("op", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("base_text", sa.Text(), server_default="", nullable=False),
        sa.Column("base_hash", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="active", nullable=False),
        sa.Column("status_reason", sa.String(), nullable=True),
        sa.Column("proposal_id", sa.String(), nullable=True),
        sa.Column("supersedes_id", sa.String(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        _timestamp("created_at"),
        _timestamp("status_changed_at"),
        sa.Column("model_missing_since", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("op IN ('append_caveat', 'replace_text')", name="ck_semantic_annotations_op"),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'orphaned', 'retired', 'superseded', 'landed')",
            name="ck_semantic_annotations_status",
        ),
    )
    op.create_index("idx_semantic_annotations_model_status", "semantic_annotations", ["model_id", "status"])
    op.create_index(
        "uq_semantic_annotations_live_replace",
        "semantic_annotations",
        [sa.text("lower(address)")],
        unique=True,
        postgresql_where=sa.text("op = 'replace_text' AND status IN ('active', 'suspended')"),
    )


def downgrade() -> None:
    op.drop_index("uq_semantic_annotations_live_replace", table_name="semantic_annotations")
    op.drop_index("idx_semantic_annotations_model_status", table_name="semantic_annotations")
    op.drop_table("semantic_annotations")
