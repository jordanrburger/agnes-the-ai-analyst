"""Unattended tool approvals for agent profiles

An unattended agent run (the agent API, a schedule, later a trigger) answers
every approval card `unattended` -> deny, so it can call no write tool at all.
This table records which tools an agent's owner lets run without a card in
such runs (§B of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-
design.md). An approval skips the card only; `tool_grants`, `check_mutating`
and the agent's connection scope still apply at the forward seam.

Named *approvals*, never "grants": `tool_grants` already means group
authorization.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0146_agent_tool_approvals
Revises: 0144_session_saved_views
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0146_agent_tool_approvals"
down_revision: str | None = "0144_session_saved_views"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_tool_approvals",
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("grant_key", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("agent_id", "grant_key", name="pk_agent_tool_approvals"),
    )


def downgrade() -> None:
    op.drop_table("agent_tool_approvals")
