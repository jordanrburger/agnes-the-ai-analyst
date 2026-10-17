"""decision requests: asks for a company decision, their votes, and decided open knowledge questions

Revision ID: 0348_decision_requests
Revises: 0347_memory_signals_personal
Create Date: 2026-10-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0348_decision_requests"
down_revision: str | Sequence[str] | None = "0347_memory_signals_personal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)
_NOW = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "decision_requests" not in tables:
        op.create_table(
            "decision_requests",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("question", sa.Text(), nullable=False),
            sa.Column("question_key", sa.Text(), nullable=False),
            sa.Column("context", sa.Text(), nullable=True),
            sa.Column("readings", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
            sa.Column(
                "domain_id", sa.String(), sa.ForeignKey("memory_domains.id", ondelete="RESTRICT"), nullable=True
            ),
            sa.Column("origin", sa.String(), nullable=False),
            sa.Column("origin_ref", sa.String(), nullable=True),
            sa.Column("status", sa.String(), nullable=False),
            sa.Column(
                "pending_decision_id",
                sa.String(),
                sa.ForeignKey("company_decisions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("requested_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("requested_at", _TS, server_default=_NOW, nullable=False),
            sa.Column("requested_via", sa.String(), nullable=False),
            sa.Column("confirmed_at", _TS, nullable=True),
            sa.Column(
                "decision_id", sa.String(), sa.ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("decided_at", _TS, nullable=True),
            sa.Column("linked_by", sa.String(), nullable=True),
            sa.Column("closed_by", sa.String(), nullable=True),
            sa.Column("closed_at", _TS, nullable=True),
            sa.Column("close_note", sa.Text(), nullable=True),
            sa.Column("escalated_at", _TS, nullable=True),
            sa.Column("created_at", _TS, server_default=_NOW, nullable=False),
            sa.Column("updated_at", _TS, server_default=_NOW, nullable=False),
            sa.CheckConstraint(
                "status IN ('draft', 'open', 'decided', 'declined', 'withdrawn')", name="ck_decision_requests_status"
            ),
            sa.CheckConstraint(
                "origin IN ('open_question', 'memory_conflict', 'decision_review', 'person', 'agent')",
                name="ck_decision_requests_origin",
            ),
            sa.CheckConstraint("requested_via IN ('web', 'cli', 'mcp', 'chat')", name="ck_decision_requests_via"),
        )
        op.create_index("ix_decision_requests_domain_status", "decision_requests", ["domain_id", "status"])
        op.create_index("ix_decision_requests_requested_by", "decision_requests", ["requested_by"])
        op.create_index(
            "uq_decision_requests_open_key",
            "decision_requests",
            ["question_key"],
            unique=True,
            postgresql_where=sa.text("status = 'open'"),
        )
    if "decision_request_votes" not in tables:
        op.create_table(
            "decision_request_votes",
            sa.Column(
                "request_id", sa.String(), sa.ForeignKey("decision_requests.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("via", sa.String(), nullable=False),
            sa.Column("created_at", _TS, server_default=_NOW, nullable=False),
            sa.PrimaryKeyConstraint("request_id", "user_id", name="pk_decision_request_votes"),
        )
        op.create_index("ix_decision_request_votes_user", "decision_request_votes", ["user_id"])
    columns = {c["name"] for c in inspector.get_columns("memory_open_questions")}
    if "decision_id" not in columns:
        op.add_column(
            "memory_open_questions",
            sa.Column(
                "decision_id", sa.String(), sa.ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
            ),
        )
    op.drop_constraint("ck_memory_open_questions_status", "memory_open_questions", type_="check")
    op.create_check_constraint(
        "ck_memory_open_questions_status", "memory_open_questions", "status IN ('answered', 'dismissed', 'decided')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM memory_open_questions WHERE status = 'decided'")
    op.drop_constraint("ck_memory_open_questions_status", "memory_open_questions", type_="check")
    op.create_check_constraint(
        "ck_memory_open_questions_status", "memory_open_questions", "status IN ('answered', 'dismissed')"
    )
    op.drop_column("memory_open_questions", "decision_id")
    op.drop_table("decision_request_votes")
    op.drop_table("decision_requests")
