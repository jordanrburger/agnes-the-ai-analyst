"""Record which tool an unattended run had refused.

A run flagged `needs_attention` auto-denied a tool call nobody was there to
approve. Its owner fixes that by approving the tool for unattended use, and
the Schedules tab's "Allow the tool it needed" opens the agent's approvals
list to do it — which, without the tool's name, is a search through every
tool the agent can reach. The name was already known when the run closed
(`unattended_denied_tool`, threaded from the chat manager) and only went into
the free-text `attention_reason`, which nothing should parse. This keeps it
as data: the first refused tool, nullable, written once at close.

PG-only, like the table (A3 PG-first ratchet): no `src/db.py` ladder step.

Revision ID: 0177_agent_runs_attention_tool
Revises: 0176_agent_runs_trigger_index
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0177_agent_runs_attention_tool"
down_revision: str | None = "0176_agent_runs_trigger_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("attention_tool", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "attention_tool")
