"""tool registry: the upstream's own readOnlyHint

Revision ID: 0338_tool_registry_read_only_hint
Revises: 0337_report_action_dispatches
Create Date: 2026-10-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0338_tool_registry_read_only_hint"
down_revision: str | None = "0337_report_action_dispatches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("tool_registry")}
    if "read_only_hint" not in columns:
        op.add_column("tool_registry", sa.Column("read_only_hint", sa.Boolean(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("tool_registry")}
    if "read_only_hint" in columns:
        op.drop_column("tool_registry", "read_only_hint")
