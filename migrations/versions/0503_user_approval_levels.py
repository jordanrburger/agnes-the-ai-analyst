from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0503_user_approval_levels"
down_revision: str | Sequence[str] | None = "0502_issue_external_resolved_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LEVELS = "('ask', 'except_critical', 'everything')"


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column("approval_level", sa.String(), nullable=True))
    op.create_check_constraint("ck_user_preferences_approval_level", "user_preferences", f"approval_level IN {_LEVELS}")
    op.create_table(
        "user_agent_approval_levels",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("user_id", "agent_id", name="pk_user_agent_approval_levels"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.CheckConstraint(f"level IN {_LEVELS}", name="ck_user_agent_approval_levels_level"),
    )


def downgrade() -> None:
    op.drop_table("user_agent_approval_levels")
    op.drop_constraint("ck_user_preferences_approval_level", "user_preferences", type_="check")
    op.drop_column("user_preferences", "approval_level")
