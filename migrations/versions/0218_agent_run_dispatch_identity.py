"""Agent runs: dispatch identity and cancel request columns

Revision ID: 0218_agent_run_dispatch_identity
Revises: 0215_issue_replies_closed
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0218_agent_run_dispatch_identity"
down_revision: str | Sequence[str] | None = "0215_issue_replies_closed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("turn_id", sa.String(), nullable=True))
    op.add_column("agent_runs", sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_runs", sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_runs", sa.Column("cancel_requested_by", sa.String(), nullable=True))
    op.add_column("agent_runs", sa.Column("cancel_signalled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "agent_runs",
        sa.Column("cancel_signal_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("agent_runs", sa.Column("cancel_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_agent_runs_cancel_unconfirmed",
        "agent_runs",
        ["cancel_signalled_at"],
        unique=False,
        postgresql_where=sa.text("cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_agent_runs_cancel_unconfirmed", table_name="agent_runs")
    op.drop_column("agent_runs", "cancel_confirmed_at")
    op.drop_column("agent_runs", "cancel_signal_attempts")
    op.drop_column("agent_runs", "cancel_signalled_at")
    op.drop_column("agent_runs", "cancel_requested_by")
    op.drop_column("agent_runs", "cancel_requested_at")
    op.drop_column("agent_runs", "dispatched_at")
    op.drop_column("agent_runs", "turn_id")
