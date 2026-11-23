from __future__ import annotations

from alembic import op

revision = "0636_settings_change_withdrawn"
down_revision = "0635_session_facets_rule_version"
branch_labels = None
depends_on = None

_WITH = "'applying', 'applied', 'pending', 'declined', 'undone', 'failed', 'withdrawn'"
_WITHOUT = "'applying', 'applied', 'pending', 'declined', 'undone', 'failed'"


def upgrade() -> None:
    op.drop_constraint("ck_agent_settings_changes_status", "agent_settings_changes", type_="check")
    op.create_check_constraint("ck_agent_settings_changes_status", "agent_settings_changes", f"status IN ({_WITH})")
    op.create_index(
        "ix_agent_settings_changes_session",
        "agent_settings_changes",
        ["session_id", "created_at"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_agent_settings_changes_session", table_name="agent_settings_changes", if_exists=True)
    op.execute("UPDATE agent_settings_changes SET status = 'declined' WHERE status = 'withdrawn'")
    op.drop_constraint("ck_agent_settings_changes_status", "agent_settings_changes", type_="check")
    op.create_check_constraint("ck_agent_settings_changes_status", "agent_settings_changes", f"status IN ({_WITHOUT})")
