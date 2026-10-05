"""Artifact access requests.

PG-ONLY (A3 ratchet): Alembic is the only schema step, no src/db.py step.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0196_artifact_access_requests"
down_revision: str | None = "0195_group_sync_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_access_requests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requester_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.Column("granted_level", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','approved','declined','resolved','cancelled')",
            name="ck_artifact_access_requests_status",
        ),
    )
    op.create_index(
        "uq_artifact_access_requests_pending",
        "artifact_access_requests",
        ["artifact_id", "requester_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "idx_artifact_access_requests_artifact_status",
        "artifact_access_requests",
        ["artifact_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_artifact_access_requests_artifact_status", table_name="artifact_access_requests")
    op.drop_index("uq_artifact_access_requests_pending", table_name="artifact_access_requests")
    op.drop_table("artifact_access_requests")
