"""business-owner routing: Decision Owner asks, asks passed on, passed-on Decision Requests

Revision ID: 0584_business_owner_routing
Revises: 0583_tool_admin_read_only
Create Date: 2026-11-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0584_business_owner_routing"
down_revision: str | Sequence[str] | None = "0583_tool_admin_read_only"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ASK_OUTCOME = "ck_memory_question_asks_outcome"
_ASK_ROUTE = "ck_memory_question_asks_routed_as"
_ORIGIN = "ck_decision_requests_origin"


def _replace_check(name: str, table: str, condition: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    _replace_check(
        _ASK_OUTCOME,
        "memory_question_asks",
        "outcome IS NULL OR outcome IN ('answered', 'not_me', 'dismissed', 'expired', 'escalated')",
    )
    _replace_check(
        _ASK_ROUTE,
        "memory_question_asks",
        "routed_as IS NULL OR routed_as IN ('metric_owner', 'teacher', 'curator', 'decision_owner', 'admin')",
    )
    _replace_check(
        _ORIGIN,
        "decision_requests",
        "origin IN ('open_question', 'memory_conflict', 'memory_proposal', 'decision_review', 'person', 'agent')",
    )
    op.add_column("decision_requests", sa.Column("passed_by", sa.String(), nullable=True))
    op.add_column("decision_requests", sa.Column("passed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_decision_requests_passed_by_users",
        "decision_requests",
        "users",
        ["passed_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.execute("UPDATE memory_question_asks SET routed_as = 'admin' WHERE routed_as = 'decision_owner'")
    op.execute("UPDATE memory_question_asks SET outcome = 'not_me' WHERE outcome = 'escalated'")
    op.drop_constraint("fk_decision_requests_passed_by_users", "decision_requests", type_="foreignkey")
    op.drop_column("decision_requests", "passed_at")
    op.drop_column("decision_requests", "passed_by")
    _replace_check(
        _ORIGIN,
        "decision_requests",
        "origin IN ('open_question', 'memory_conflict', 'decision_review', 'person', 'agent')",
    )
    _replace_check(
        _ASK_ROUTE,
        "memory_question_asks",
        "routed_as IS NULL OR routed_as IN ('metric_owner', 'teacher', 'curator', 'admin')",
    )
    _replace_check(
        _ASK_OUTCOME,
        "memory_question_asks",
        "outcome IS NULL OR outcome IN ('answered', 'not_me', 'dismissed', 'expired')",
    )
