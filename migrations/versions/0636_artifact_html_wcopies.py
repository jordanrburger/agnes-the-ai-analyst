"""artifact HTML working copies: a private, revisioned copy of an HTML artifact only its editor sees

Revision ID: 0636_artifact_html_wcopies
Revises: 0635_session_facets_rule_version
Create Date: 2026-11-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0636_artifact_html_wcopies"
down_revision: str | Sequence[str] | None = "0635_session_facets_rule_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_html_working_copies",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('html', 'composed')", name="ck_artifact_html_working_copies_kind"),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_html_working_copies_artifact", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["users.id"], name="fk_artifact_html_working_copies_owner", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artifact_id", "owner_user_id", name="uq_artifact_html_working_copies_owner"),
    )
    op.create_table(
        "artifact_working_copy_revisions",
        sa.Column("working_copy_id", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("html", sa.Text(), nullable=False),
        sa.Column("companion", sa.Text(), nullable=True),
        sa.Column("parts", postgresql.JSONB(), nullable=True),
        sa.Column("html_sha256", sa.Text(), nullable=False),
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
            ["artifact_html_working_copies.id"],
            name="fk_artifact_working_copy_revisions_copy",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("working_copy_id", "revision"),
    )
    op.create_index(
        "uq_artifact_working_copy_revisions_key",
        "artifact_working_copy_revisions",
        ["working_copy_id", "key_sha256"],
        unique=True,
        postgresql_where=sa.text("key_sha256 IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_artifact_working_copy_revisions_key", table_name="artifact_working_copy_revisions")
    op.drop_table("artifact_working_copy_revisions")
    op.drop_table("artifact_html_working_copies")
