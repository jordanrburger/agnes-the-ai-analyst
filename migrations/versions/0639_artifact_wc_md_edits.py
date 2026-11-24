"""artifact_working_copy_md_edits: the Agnes edits kept on a Markdown working copy so each can be undone

Revision ID: 0639_artifact_wc_md_edits
Revises: 0638_artifact_html_wcopies
Create Date: 2026-11-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0639_artifact_wc_md_edits"
down_revision: str | Sequence[str] | None = "0638_artifact_html_wcopies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_working_copy_md_edits",
        sa.Column("working_copy_id", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("before_revision", sa.Integer(), nullable=False),
        sa.Column("markdown_before", sa.Text(), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("ops", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("receipt", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("restored_from", sa.Integer(), nullable=True),
        sa.Column("chat_session_id", sa.Text(), nullable=True),
        sa.Column("turn_id", sa.Text(), nullable=True),
        sa.Column("key_sha256", sa.Text(), nullable=True),
        sa.Column("request_sha256", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["working_copy_id"],
            ["artifact_working_copies.id"],
            name="fk_artifact_working_copy_md_edits_copy",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("working_copy_id", "revision"),
    )
    op.create_index(
        "uq_artifact_working_copy_md_edits_key",
        "artifact_working_copy_md_edits",
        ["working_copy_id", "key_sha256"],
        unique=True,
        postgresql_where=sa.text("key_sha256 IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_artifact_working_copy_md_edits_key", table_name="artifact_working_copy_md_edits")
    op.drop_table("artifact_working_copy_md_edits")
