"""passthrough tool names: only letters, digits, '_' and '-'

Revision ID: 0696_passthrough_tool_names
Revises: 0695_absences_view_one_account
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0696_passthrough_tool_names"
down_revision: str | Sequence[str] | None = "0695_absences_view_one_account"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _reserved_check():
    try:
        from app.api.mcp.foundation_tools import is_reserved_tool_name
    except Exception:
        return lambda _name: False
    return is_reserved_tool_name


def upgrade() -> None:
    from src.mcp_tool_shape import passthrough_renames

    bind = op.get_bind()
    if "tool_registry" not in set(sa.inspect(bind).get_table_names()):
        return
    rows = bind.execute(
        sa.text(
            "SELECT tool_id, exposed_name FROM tool_registry WHERE mode = 'passthrough' ORDER BY created_at, tool_id"
        )
    ).all()
    renames = passthrough_renames(((row.tool_id, row.exposed_name or "") for row in rows), _reserved_check())
    for tool_id, name in renames.items():
        bind.execute(
            sa.text("UPDATE tool_registry SET exposed_name = :name, updated_at = now() WHERE tool_id = :tool_id"),
            {"name": name, "tool_id": tool_id},
        )


def downgrade() -> None:
    pass
