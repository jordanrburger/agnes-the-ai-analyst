"""company decision usage: which decisions were delivered or retrieved for which user and thread

Revision ID: 0344_company_decision_usage
Revises: 0343_standing_instr_lineage
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0344_company_decision_usage"
down_revision: str | Sequence[str] | None = "0343_standing_instr_lineage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    if "company_decision_usage" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "company_decision_usage",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column(
            "decision_id", sa.String(), sa.ForeignKey("company_decisions.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("first_seen_at", _TS, server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("last_seen_at", _TS, server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint(
            "source", "thread_id", "decision_id", "kind", "user_id", name="pk_company_decision_usage"
        ),
        sa.CheckConstraint("kind IN ('delivered', 'retrieved')", name="ck_company_decision_usage_kind"),
    )
    op.create_index(
        "idx_company_decision_usage_decision_seen", "company_decision_usage", ["decision_id", "last_seen_at"]
    )


def downgrade() -> None:
    op.drop_index("idx_company_decision_usage_decision_seen", table_name="company_decision_usage")
    op.drop_table("company_decision_usage")
