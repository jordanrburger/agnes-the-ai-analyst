"""agent flags: report name, documents, amounts, check, period, blocks the close, primary action,
entity, last dismissal

Revision ID: 0728_agent_flag_details
Revises: 0727_chat_scoring_binding
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0728_agent_flag_details"
down_revision: str | Sequence[str] | None = "0727_chat_scoring_binding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    ("report_label", sa.String(), None),
    ("documents", postgresql.JSONB(), None),
    ("amounts", postgresql.JSONB(), None),
    ("check_label", sa.String(), None),
    ("period", sa.String(), None),
    ("blocks_close", sa.Boolean(), sa.text("false")),
    ("action_label", sa.String(), None),
    ("action_link", sa.Text(), None),
    ("entity", sa.String(), None),
    ("entity_label", sa.String(), None),
    ("last_dismissal", postgresql.JSONB(), None),
)


def upgrade() -> None:
    have: set[str] = set()
    if not op.get_context().as_sql:
        have = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("agent_flags")}
    for name, type_, default in _COLUMNS:
        if name in have:
            continue
        op.add_column(
            "agent_flags",
            sa.Column(name, type_, nullable=default is None, server_default=default),
        )


def downgrade() -> None:
    for name, _type, _default in reversed(_COLUMNS):
        op.drop_column("agent_flags", name)
