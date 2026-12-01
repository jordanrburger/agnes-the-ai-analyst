"""merge the user_agent_admin_tools line with the lifted agent_flags line

Revision ID: 0698_merge_admin_tools_lift
Revises: 0696_user_agent_admin_tools, 0698_agent_flags
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0698_merge_admin_tools_lift"
down_revision: str | Sequence[str] | None = ("0696_user_agent_admin_tools", "0698_agent_flags")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
