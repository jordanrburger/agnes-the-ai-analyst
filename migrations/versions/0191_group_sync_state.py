"""Per-(user, source) group sync clock and directory binding.

PG-ONLY (A3 ratchet): Alembic is the only schema step, no src/db.py step.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0191_group_sync_state"
down_revision: str | None = "0190_artifact_content_systems"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "group_sync_state",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.String(), nullable=True),
        sa.Column("applied_fetch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("external_tenant", sa.String(), nullable=True),
        sa.Column("login_at_link", sa.String(), nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("user_id", "source"),
    )
    op.create_index(
        "uq_group_sync_state_external",
        "group_sync_state",
        ["source", "external_tenant", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_group_sync_state_external", table_name="group_sync_state")
    op.drop_table("group_sync_state")
