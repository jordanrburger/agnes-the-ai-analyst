from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0507_teams_identities"
down_revision: str | Sequence[str] | None = "0506_chat_feedback_reasons"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "teams_identities",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("aad_object_id", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=True),
        sa.Column("bound_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("tenant_id", "aad_object_id", name="uq_teams_identities_account"),
    )
    op.create_table(
        "teams_binding_codes",
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("aad_object_id", sa.String(), nullable=False),
        sa.Column("code_hash", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_in_window", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "aad_object_id", name="pk_teams_binding_codes"),
        sa.UniqueConstraint("code_hash", name="uq_teams_binding_codes_code_hash"),
    )


def downgrade() -> None:
    op.drop_table("teams_binding_codes")
    op.drop_table("teams_identities")
