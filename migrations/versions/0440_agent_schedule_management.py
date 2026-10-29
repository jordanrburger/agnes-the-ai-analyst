"""agent schedule management: configuration revision on schedules, action and target on proposals

Revision ID: 0440_agent_schedule_management
Revises: 0439_audit_capture_opaque
Create Date: 2026-10-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0440_agent_schedule_management"
down_revision: str | Sequence[str] | None = "0439_audit_capture_opaque"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUS_CHECK = "ck_agent_schedule_proposals_status"
_ACTION_CHECK = "ck_agent_schedule_proposals_action"


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "config_revision" not in _columns("agent_schedules"):
        op.add_column(
            "agent_schedules",
            sa.Column("config_revision", sa.Integer(), nullable=False, server_default=sa.text("1")),
        )
    existing = _columns("agent_schedule_proposals")
    if "action" not in existing:
        op.add_column(
            "agent_schedule_proposals",
            sa.Column("action", sa.String(), nullable=False, server_default=sa.text("'create'")),
        )
    if "target_schedule_id" not in existing:
        op.add_column("agent_schedule_proposals", sa.Column("target_schedule_id", sa.String(), nullable=True))
    if "expected_revision" not in existing:
        op.add_column("agent_schedule_proposals", sa.Column("expected_revision", sa.Integer(), nullable=True))
    if "before" not in existing:
        op.add_column("agent_schedule_proposals", sa.Column("before", postgresql.JSONB(), nullable=True))
    checks = {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints("agent_schedule_proposals")}
    if _STATUS_CHECK in checks:
        op.drop_constraint(_STATUS_CHECK, "agent_schedule_proposals", type_="check")
    op.execute("UPDATE agent_schedule_proposals SET status = 'applied' WHERE status = 'created'")
    op.create_check_constraint(
        _STATUS_CHECK,
        "agent_schedule_proposals",
        "status IN ('pending', 'applied', 'declined', 'expired', 'superseded')",
    )
    if _ACTION_CHECK not in checks:
        op.create_check_constraint(
            _ACTION_CHECK,
            "agent_schedule_proposals",
            "action IN ('create', 'update', 'pause', 'resume', 'delete')",
        )


def downgrade() -> None:
    op.drop_constraint(_ACTION_CHECK, "agent_schedule_proposals", type_="check")
    op.drop_constraint(_STATUS_CHECK, "agent_schedule_proposals", type_="check")
    op.execute("UPDATE agent_schedule_proposals SET status = 'declined' WHERE status = 'superseded'")
    op.execute("UPDATE agent_schedule_proposals SET status = 'created' WHERE status = 'applied'")
    op.create_check_constraint(
        _STATUS_CHECK, "agent_schedule_proposals", "status IN ('pending', 'created', 'declined', 'expired')"
    )
    op.drop_column("agent_schedule_proposals", "before")
    op.drop_column("agent_schedule_proposals", "expected_revision")
    op.drop_column("agent_schedule_proposals", "target_schedule_id")
    op.drop_column("agent_schedule_proposals", "action")
    op.drop_column("agent_schedules", "config_revision")
