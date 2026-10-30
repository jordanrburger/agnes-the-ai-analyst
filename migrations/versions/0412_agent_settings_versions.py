"""agent self setup: a priorities block per agent and the previous version of its settings for undo

Revision ID: 0412_agent_settings_versions
Revises: 0411_agent_task_wait
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0412_agent_settings_versions"
down_revision: str | Sequence[str] | None = "0411_agent_task_wait"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "agent_priorities" not in existing:
        _create_priorities()
    if "agent_settings_versions" not in existing:
        _create_settings_versions()


def _create_priorities() -> None:
    op.create_table(
        "agent_priorities",
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
    )


def _create_settings_versions() -> None:
    op.create_table(
        "agent_settings_versions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("replaced_by_user_id", sa.String(), nullable=True),
        sa.Column("reason", sa.String(), nullable=False, server_default="update"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
    )
    op.create_index("ix_agent_settings_versions_agent", "agent_settings_versions", ["agent_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_settings_versions_agent", table_name="agent_settings_versions")
    op.drop_table("agent_settings_versions")
    op.drop_table("agent_priorities")
