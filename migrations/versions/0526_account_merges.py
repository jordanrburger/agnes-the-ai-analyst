from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0526_account_merges"
down_revision: str | Sequence[str] | None = "0525_artifact_owner_transfers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "account_merges" in existing:
        return
    op.create_table(
        "account_merges",
        sa.Column("merged_user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("survivor_user_id", sa.Text(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("merged_by", sa.Text(), nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("kept_email", sa.Text(), nullable=False),
        sa.Column("report", postgresql.JSONB(), nullable=False),
        sa.Column("files_status", sa.Text(), nullable=False),
        sa.Column("files_report", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.CheckConstraint("kept_email IN ('survivor','merged')", name="ck_account_merges_kept_email"),
        sa.CheckConstraint("files_status IN ('pending','done','partial')", name="ck_account_merges_files_status"),
    )
    op.create_index("ix_account_merges_survivor", "account_merges", ["survivor_user_id"])


def downgrade() -> None:
    op.drop_index("ix_account_merges_survivor", table_name="account_merges")
    op.drop_table("account_merges")
