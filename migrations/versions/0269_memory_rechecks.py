"""memory re-checks: check evaluations on memory items, and their re-check timestamps

Revision ID: 0269_memory_rechecks
Revises: 0268_memory_open_questions, 0268_marketplace_token_expiry
Create Date: 2026-10-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0269_memory_rechecks"
down_revision: str | Sequence[str] | None = ("0268_memory_open_questions", "0268_marketplace_token_expiry")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVALUATIONS = "memory_check_evaluations"
_SUBJECT = (
    "(trigger = 'recheck' AND item_id IS NOT NULL AND proposal_id IS NULL) "
    "OR (trigger <> 'recheck' AND proposal_id IS NOT NULL AND item_id IS NULL)"
)


def upgrade() -> None:
    op.alter_column(_EVALUATIONS, "proposal_id", existing_type=sa.String(), nullable=True)
    op.add_column(
        _EVALUATIONS,
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=True),
    )
    op.add_column(_EVALUATIONS, sa.Column("item_revision", sa.Integer(), nullable=True))
    op.drop_constraint("ck_memory_check_evaluations_trigger", _EVALUATIONS, type_="check")
    op.create_check_constraint(
        "ck_memory_check_evaluations_trigger", _EVALUATIONS, "trigger IN ('proposal', 'manual', 'recheck')"
    )
    op.create_check_constraint("ck_memory_check_evaluations_subject", _EVALUATIONS, _SUBJECT)
    op.create_index("idx_memory_check_evaluations_item", _EVALUATIONS, ["item_id", "started_at"])
    op.create_index(
        "uq_memory_check_evaluations_running_item",
        _EVALUATIONS,
        ["item_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running' AND item_id IS NOT NULL"),
    )
    op.drop_constraint("ck_memory_check_runs_role", "memory_check_runs", type_="check")
    op.create_check_constraint(
        "ck_memory_check_runs_role", "memory_check_runs", "role IN ('proposal', 'regression', 'recheck')"
    )
    op.add_column("memory_items", sa.Column("recheck_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_items", sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.execute("DELETE FROM memory_check_evaluations WHERE trigger = 'recheck'")
    op.drop_column("memory_items", "last_checked_at")
    op.drop_column("memory_items", "recheck_requested_at")
    op.drop_constraint("ck_memory_check_runs_role", "memory_check_runs", type_="check")
    op.create_check_constraint("ck_memory_check_runs_role", "memory_check_runs", "role IN ('proposal', 'regression')")
    op.drop_index("uq_memory_check_evaluations_running_item", table_name=_EVALUATIONS)
    op.drop_index("idx_memory_check_evaluations_item", table_name=_EVALUATIONS)
    op.drop_constraint("ck_memory_check_evaluations_subject", _EVALUATIONS, type_="check")
    op.drop_constraint("ck_memory_check_evaluations_trigger", _EVALUATIONS, type_="check")
    op.create_check_constraint("ck_memory_check_evaluations_trigger", _EVALUATIONS, "trigger IN ('proposal', 'manual')")
    op.drop_column(_EVALUATIONS, "item_revision")
    op.drop_column(_EVALUATIONS, "item_id")
    op.alter_column(_EVALUATIONS, "proposal_id", existing_type=sa.String(), nullable=False)
