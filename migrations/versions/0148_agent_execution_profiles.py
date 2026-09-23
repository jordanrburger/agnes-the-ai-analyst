"""Per-agent execution profile (sandbox template, egress, turn/time/USD limits)

§E of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md.
Sandbox image, egress, max turns, tool timeout and spend were instance-wide
(`chat.docker_image`, `KAI_SANDBOX_IMAGE`, engine constants). An agent's owner
can now narrow them per agent, inside the operator's `agents.execution`
bounds. One row per agent; no row = instance defaults.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0148_agent_execution_profiles
Revises: 0144_session_saved_views
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0148_agent_execution_profiles"
down_revision: str | None = "0144_session_saved_views"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_execution_profiles",
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("sandbox_template", sa.String(), nullable=True),
        sa.Column("egress_allow", sa.Text(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column("max_turns", sa.Integer(), nullable=True),
        sa.Column("tool_timeout_s", sa.Integer(), nullable=True),
        sa.Column("run_budget_usd", sa.Numeric(12, 4), nullable=True),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("agent_id"),
    )


def downgrade() -> None:
    op.drop_table("agent_execution_profiles")
