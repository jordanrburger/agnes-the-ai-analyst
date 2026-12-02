"""brain_score: sets, personas, questions, expectations, runs, attempts and expectation history

Revision ID: 0725_brain_score
Revises: 0724_brief_document_subject
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0725_brain_score"
down_revision: str | Sequence[str] | None = "0724_brief_document_subject"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("CURRENT_TIMESTAMP")


def _ts(name: str, *, nullable: bool = False, default: bool = True) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=_NOW if default and not nullable else None, nullable=nullable
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "brain_score_sets",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("archived_at", nullable=True),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "uq_brain_score_sets_pinned", "brain_score_sets", ["pinned"], unique=True, postgresql_where=sa.text("pinned")
    )

    op.create_table(
        "brain_score_personas",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("set_id", sa.String(), sa.ForeignKey("brain_score_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("reach_note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        _ts("created_at"),
        _ts("archived_at", nullable=True),
        sa.UniqueConstraint("set_id", "user_id", name="uq_brain_score_personas_set_user"),
    )

    op.create_table(
        "brain_score_questions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("set_id", sa.String(), sa.ForeignKey("brain_score_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("repeats", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("trusted_path", postgresql.JSONB(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        _ts("archived_at", nullable=True),
        sa.CheckConstraint("repeats BETWEEN 1 AND 5", name="ck_brain_score_questions_repeats"),
    )
    op.create_index("ix_brain_score_questions_set_position", "brain_score_questions", ["set_id", "position"])

    op.create_table(
        "brain_score_expectations",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "question_id", sa.String(), sa.ForeignKey("brain_score_questions.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "persona_id", sa.String(), sa.ForeignKey("brain_score_personas.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("expected_text", sa.Text(), nullable=False),
        sa.Column("checks", postgresql.JSONB(), nullable=False),
        sa.Column("checks_summary", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_by", sa.String(), nullable=False),
        _ts("updated_at"),
        _ts("removed_at", nullable=True),
        sa.UniqueConstraint("question_id", "persona_id", name="uq_brain_score_expectations_pair"),
    )
    op.create_index("ix_brain_score_expectations_persona", "brain_score_expectations", ["persona_id"])

    op.create_table(
        "brain_score_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("set_id", sa.String(), sa.ForeignKey("brain_score_sets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("started_by", sa.String(), nullable=False),
        sa.Column("started_by_token_kind", sa.String(), nullable=False),
        sa.Column("agnes_version", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="queued"),
        sa.Column("plan", postgresql.JSONB(), nullable=False),
        sa.Column("plan_hash", sa.String(), nullable=False),
        sa.Column("estimate_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("budget_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("reserved_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("coverage", postgresql.JSONB(), nullable=True),
        sa.Column("breakdown", postgresql.JSONB(), nullable=True),
        sa.Column("idempotency_key", sa.String(), nullable=True),
        sa.Column("job_id", sa.String(), nullable=True),
        sa.Column("stop_reason", sa.String(), nullable=True),
        _ts("started_at"),
        _ts("finished_at", nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'finished', 'incomplete', 'stopped_budget', 'cancelled', "
            "'stopped_authority')",
            name="ck_brain_score_runs_status",
        ),
        sa.UniqueConstraint("set_id", "idempotency_key", name="uq_brain_score_runs_idempotency"),
    )
    op.create_index("ix_brain_score_runs_set_started", "brain_score_runs", ["set_id", "started_at"])

    op.create_table(
        "brain_score_attempts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("brain_score_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "question_id", sa.String(), sa.ForeignKey("brain_score_questions.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "persona_id", sa.String(), sa.ForeignKey("brain_score_personas.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("repeat_index", sa.Integer(), nullable=False),
        sa.Column("slot_order", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("answer_grade", sa.String(), nullable=True),
        sa.Column("original_answer_grade", sa.String(), nullable=True),
        sa.Column("path_grade", sa.String(), nullable=True),
        sa.Column("points", sa.Float(), nullable=True),
        sa.Column("leak", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("steps", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("reserved_usd", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("tools", postgresql.JSONB(), nullable=True),
        sa.Column("diagnosis", postgresql.JSONB(), nullable=True),
        sa.Column("drift", postgresql.JSONB(), nullable=True),
        sa.Column("answer_detail", postgresql.JSONB(), nullable=True),
        sa.Column("drift_state", sa.String(), nullable=True),
        sa.Column("drift_decided_by", sa.String(), nullable=True),
        sa.Column("drift_decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_proposal_id", sa.String(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("run_id", "question_id", "persona_id", "repeat_index", name="uq_brain_score_attempts_slot"),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'done', 'error', 'skipped')", name="ck_brain_score_attempts_status"
        ),
        sa.CheckConstraint(
            "drift_state IS NULL OR drift_state IN ('open', 'confirmed', 'rejected')",
            name="ck_brain_score_attempts_drift_state",
        ),
    )
    op.create_index(
        "ix_brain_score_attempts_claim", "brain_score_attempts", ["run_id", "persona_id", "status", "slot_order"]
    )
    op.create_index("ix_brain_score_attempts_question_persona", "brain_score_attempts", ["question_id", "persona_id"])
    op.create_index(
        "ix_brain_score_attempts_open_drift",
        "brain_score_attempts",
        ["run_id"],
        postgresql_where=sa.text("drift_state = 'open'"),
    )

    op.create_table(
        "brain_score_expectation_history",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "expectation_id",
            sa.String(),
            sa.ForeignKey("brain_score_expectations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expected_text", sa.Text(), nullable=False),
        sa.Column("checks", postgresql.JSONB(), nullable=False),
        sa.Column("checks_summary", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("changed_by", sa.String(), nullable=False),
        _ts("changed_at"),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column(
            "evidence_attempt_id",
            sa.String(),
            sa.ForeignKey("brain_score_attempts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("reason IN ('edited', 'confirmed_drift')", name="ck_brain_score_expectation_history_reason"),
        sa.UniqueConstraint("expectation_id", "version", name="uq_brain_score_expectation_history_version"),
    )


def downgrade() -> None:
    op.drop_table("brain_score_expectation_history")
    op.drop_index("ix_brain_score_attempts_open_drift", table_name="brain_score_attempts")
    op.drop_index("ix_brain_score_attempts_question_persona", table_name="brain_score_attempts")
    op.drop_index("ix_brain_score_attempts_claim", table_name="brain_score_attempts")
    op.drop_table("brain_score_attempts")
    op.drop_index("ix_brain_score_runs_set_started", table_name="brain_score_runs")
    op.drop_table("brain_score_runs")
    op.drop_index("ix_brain_score_expectations_persona", table_name="brain_score_expectations")
    op.drop_table("brain_score_expectations")
    op.drop_index("ix_brain_score_questions_set_position", table_name="brain_score_questions")
    op.drop_table("brain_score_questions")
    op.drop_table("brain_score_personas")
    op.drop_index("uq_brain_score_sets_pinned", table_name="brain_score_sets")
    op.drop_table("brain_score_sets")
