from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0646_artifact_data_approvals"
down_revision = "0645_session_facets_brain_use"
branch_labels = None
depends_on = None

STATUSES = "'pending', 'approved', 'declined', 'revoked', 'lapsed', 'withdrawn'"


def upgrade() -> None:
    op.create_table(
        "artifact_data_approvals",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("identity_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tables", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("lapse_reason", sa.String(), nullable=True),
        sa.Column("requested_by", sa.String(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by", sa.String(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(f"status IN ({STATUSES})", name="ck_artifact_data_approvals_status"),
        sa.CheckConstraint("jsonb_typeof(tables) = 'array'", name="ck_artifact_data_approvals_tables"),
    )
    op.create_index(
        "uq_artifact_data_approvals_open",
        "artifact_data_approvals",
        ["artifact_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'approved')"),
    )
    op.create_index("ix_artifact_data_approvals_user", "artifact_data_approvals", ["user_id"])
    op.create_index("ix_artifact_data_approvals_identity", "artifact_data_approvals", ["identity_user_id"])
    op.add_column("artifact_data_snapshots", sa.Column("source_tables", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("artifact_data_snapshots", "source_tables")
    op.drop_index("ix_artifact_data_approvals_identity", table_name="artifact_data_approvals")
    op.drop_index("ix_artifact_data_approvals_user", table_name="artifact_data_approvals")
    op.drop_index("uq_artifact_data_approvals_open", table_name="artifact_data_approvals")
    op.drop_table("artifact_data_approvals")
