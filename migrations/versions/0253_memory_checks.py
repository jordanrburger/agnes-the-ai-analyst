"""memory checks: checks, evaluations, runs and attempts, plus the drafted state for open memory proposals

Revision ID: 0253_memory_checks
Revises: 0252_chat_upload_conversions
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0253_memory_checks"
down_revision: str | Sequence[str] | None = "0252_chat_upload_conversions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    op.create_table(
        "memory_checks",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False, server_default="question"),
        sa.Column("title", sa.String(), nullable=False, server_default=""),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column("expectations", postgresql.JSONB(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("source_ref", sa.String(), nullable=True),
        sa.Column(
            "proposal_id", sa.String(), sa.ForeignKey("improvement_proposals.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="active"),
        sa.Column("runs_per_check", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint("kind IN ('question')", name="ck_memory_checks_kind"),
        sa.CheckConstraint("status IN ('active', 'superseded', 'retired')", name="ck_memory_checks_status"),
        sa.CheckConstraint("origin IN ('from_proposal', 'authored')", name="ck_memory_checks_origin"),
    )
    op.create_index("idx_memory_checks_proposal", "memory_checks", ["proposal_id"])
    op.create_index("idx_memory_checks_item_status", "memory_checks", ["item_id", "status"])

    op.create_table(
        "memory_check_evaluations",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "proposal_id", sa.String(), sa.ForeignKey("improvement_proposals.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="running"),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("runs_per_arm", sa.Integer(), nullable=False),
        sa.Column("margin", sa.Float(), nullable=False),
        sa.Column("regression_check_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("baseline_rate", sa.Float(), nullable=True),
        sa.Column("candidate_rate", sa.Float(), nullable=True),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("leased_by", sa.String(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("trigger IN ('proposal', 'manual')", name="ck_memory_check_evaluations_trigger"),
        sa.CheckConstraint(
            "status IN ('running', 'verified', 'unverified', 'abandoned')", name="ck_memory_check_evaluations_status"
        ),
    )
    op.create_index(
        "idx_memory_check_evaluations_proposal", "memory_check_evaluations", ["proposal_id", "started_at"]
    )
    op.create_index(
        "uq_memory_check_evaluations_running",
        "memory_check_evaluations",
        ["proposal_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )

    op.create_table(
        "memory_check_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "evaluation_id",
            sa.String(),
            sa.ForeignKey("memory_check_evaluations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("check_id", sa.String(), sa.ForeignKey("memory_checks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("arm", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("overlay", postgresql.JSONB(), nullable=True),
        sa.Column("verdict", sa.String(), nullable=True),
        sa.Column("passes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detail", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("retrieval_set", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("attempts_detail", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("knowledge_fingerprint", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("arm IN ('baseline', 'candidate')", name="ck_memory_check_runs_arm"),
        sa.CheckConstraint("role IN ('proposal', 'regression')", name="ck_memory_check_runs_role"),
        sa.CheckConstraint(
            "verdict IS NULL OR verdict IN ('pass', 'fail', 'flaky', 'error')", name="ck_memory_check_runs_verdict"
        ),
        sa.UniqueConstraint("evaluation_id", "check_id", "arm", name="uq_memory_check_runs_eval_check_arm"),
    )

    op.create_table(
        "memory_check_attempts",
        sa.Column("session_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("memory_check_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("evaluation_id", sa.String(), nullable=False),
        sa.Column("check_id", sa.String(), nullable=False),
        sa.Column("arm", sa.String(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("proposal_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("status", sa.String(), nullable=False, server_default="running"),
        sa.Column("rules_fingerprint", sa.String(), nullable=True),
        sa.Column("overlay_fingerprint", sa.String(), nullable=True),
        sa.Column("detail", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("arm IN ('baseline', 'candidate')", name="ck_memory_check_attempts_arm"),
        sa.CheckConstraint("status IN ('running', 'passed', 'failed', 'error')", name="ck_memory_check_attempts_status"),
    )
    op.create_index("idx_memory_check_attempts_run", "memory_check_attempts", ["run_id", "ordinal"])
    op.create_index(
        "uq_memory_check_attempts_live_position",
        "memory_check_attempts",
        ["run_id", "ordinal"],
        unique=True,
        postgresql_where=sa.text("status IN ('running', 'passed', 'failed')"),
    )

    op.execute(
        "UPDATE improvement_proposals SET status = 'drafted', updated_at = CURRENT_TIMESTAMP "
        "WHERE target_kind = 'memory' AND status = 'unverified'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE improvement_proposals SET status = 'unverified', updated_at = CURRENT_TIMESTAMP "
        "WHERE target_kind = 'memory' AND status IN ('drafted', 'evaluating')"
    )
    op.drop_index("uq_memory_check_attempts_live_position", table_name="memory_check_attempts")
    op.drop_index("idx_memory_check_attempts_run", table_name="memory_check_attempts")
    op.drop_table("memory_check_attempts")
    op.drop_table("memory_check_runs")
    op.drop_index("uq_memory_check_evaluations_running", table_name="memory_check_evaluations")
    op.drop_index("idx_memory_check_evaluations_proposal", table_name="memory_check_evaluations")
    op.drop_table("memory_check_evaluations")
    op.drop_index("idx_memory_checks_item_status", table_name="memory_checks")
    op.drop_index("idx_memory_checks_proposal", table_name="memory_checks")
    op.drop_table("memory_checks")
