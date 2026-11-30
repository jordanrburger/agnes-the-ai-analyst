"""passthrough tool names: only letters, digits, '_' and '-'

Revision ID: 0696_passthrough_tool_names
Revises: 0695_absences_view_one_account
Create Date: 2026-11-30
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0696_passthrough_tool_names"
down_revision: str | Sequence[str] | None = "0695_absences_view_one_account"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOT_ALLOWED = re.compile(r"[^A-Za-z0-9_-]")


def _free_name(wanted: str, taken: set[str]) -> str:
    candidate, suffix = wanted, 2
    while candidate in taken:
        candidate, suffix = f"{wanted}_{suffix}", suffix + 1
    return candidate


def upgrade() -> None:
    bind = op.get_bind()
    if "tool_registry" not in set(sa.inspect(bind).get_table_names()):
        return
    rows = bind.execute(
        sa.text(
            "SELECT tool_id, exposed_name FROM tool_registry WHERE mode = 'passthrough' ORDER BY created_at, tool_id"
        )
    ).all()
    taken = {row.exposed_name for row in rows}
    for row in rows:
        if not _NOT_ALLOWED.search(row.exposed_name or ""):
            continue
        renamed = _free_name(_NOT_ALLOWED.sub("_", row.exposed_name), taken)
        taken.add(renamed)
        bind.execute(
            sa.text("UPDATE tool_registry SET exposed_name = :name, updated_at = now() WHERE tool_id = :tool_id"),
            {"name": renamed, "tool_id": row.tool_id},
        )


def downgrade() -> None:
    pass
