"""Workflow runs remember how long they have been blocked and how many ticks were lost; an attempt can be not sent

Revision ID: 0678_workflow_run_reliability
Revises: 0677_brain_conflict_comments
Create Date: 2026-11-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0678_workflow_run_reliability"
down_revision: str | Sequence[str] | None = "0677_brain_conflict_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ATTEMPT_STATE = "ck_workflow_attempts_state"
_BEFORE = "state IN ('claimed', 'sent', 'accepted', 'rejected', 'unknown')"
_AFTER = "state IN ('claimed', 'sent', 'accepted', 'rejected', 'unknown', 'not_sent')"


def upgrade() -> None:
    op.add_column("workflow_runs", sa.Column("blocked_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workflow_runs", sa.Column("blocked_code", sa.String(), nullable=True))
    op.add_column("workflow_runs", sa.Column("tick_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workflow_runs", sa.Column("lost_ticks", sa.Integer(), nullable=False, server_default=sa.text("0")))
    op.drop_constraint(_ATTEMPT_STATE, "workflow_attempts", type_="check")
    op.create_check_constraint(_ATTEMPT_STATE, "workflow_attempts", _AFTER)


def downgrade() -> None:
    op.execute("UPDATE workflow_attempts SET state = 'rejected' WHERE state = 'not_sent'")
    op.drop_constraint(_ATTEMPT_STATE, "workflow_attempts", type_="check")
    op.create_check_constraint(_ATTEMPT_STATE, "workflow_attempts", _BEFORE)
    op.drop_column("workflow_runs", "lost_ticks")
    op.drop_column("workflow_runs", "tick_started_at")
    op.drop_column("workflow_runs", "blocked_code")
    op.drop_column("workflow_runs", "blocked_since")
