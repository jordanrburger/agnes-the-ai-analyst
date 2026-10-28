"""Outbound phone calls placed by workflow phone.call steps

The downgrade turns budget reservations of kind phone_call into model_call, the closest older kind:
a reservation that pays for a Gemini Live conversation. It is not step, whose unknown reservations the agent-run
reconciler settles.

Revision ID: 0426_voice_outbound_calls
Revises: 0425_cant_answer_reports
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0426_voice_outbound_calls"
down_revision: str | Sequence[str] | None = "0425_cant_answer_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATES = (
    "intent",
    "submitting",
    "placement_unknown",
    "queued",
    "ringing",
    "in_progress",
    "stop_pending",
    "ended",
    "result_pending",
    "done",
    "failed",
    "cancelled",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "voice_outbound_calls",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("correlation_id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=True),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("step_run_id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=False),
        sa.Column("invocation_key", sa.String(), nullable=False),
        sa.Column("reservation_id", sa.String(), nullable=True),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("to_e164", sa.String(), nullable=False),
        sa.Column("caller_id", sa.String(), nullable=False),
        sa.Column("brief", sa.Text(), nullable=False),
        sa.Column("questions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("payload_digest", sa.String(), nullable=False),
        sa.Column("plan", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'intent'"), nullable=False),
        sa.Column("counts_toward_cap", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("stop_reason", sa.String(), nullable=True),
        sa.Column("model_attempts_started", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("model_attempts_finished", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("model_last_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_status", sa.String(), nullable=True),
        sa.Column("twilio_call_sid", sa.String(), nullable=True),
        sa.Column("voice_call_id", sa.String(), nullable=True),
        sa.Column("transcript_session_id", sa.String(), nullable=True),
        sa.Column("call_seconds", sa.Integer(), nullable=True),
        sa.Column("conversation_limit_s", sa.Integer(), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("gemini_cost_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("twilio_cost", sa.Numeric(14, 6), nullable=True),
        sa.Column("twilio_currency", sa.String(), nullable=True),
        sa.Column("summary_cost_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("reserved_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("cost_final", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("cost_settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("placement_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("conversation_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("post_processing_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hangup_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_job_enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(_in("state", STATES), name="ck_voice_outbound_calls_state"),
        sa.CheckConstraint(_in("language", ("cs", "en")), name="ck_voice_outbound_calls_language"),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_voice_outbound_calls"),
        sa.UniqueConstraint("correlation_id", name="uq_voice_outbound_calls_correlation"),
        sa.UniqueConstraint("invocation_id", name="uq_voice_outbound_calls_invocation"),
        sa.UniqueConstraint("root_run_id", "invocation_key", name="uq_voice_outbound_calls_root_key"),
        sa.UniqueConstraint("twilio_call_sid", name="uq_voice_outbound_calls_sid"),
    )
    op.create_index("ix_voice_outbound_calls_created", "voice_outbound_calls", ["created_at"])
    op.create_index(
        "ix_voice_outbound_calls_open",
        "voice_outbound_calls",
        ["state", "updated_at"],
        postgresql_where=sa.text("state <> 'done' AND state <> 'failed' AND state <> 'cancelled'"),
    )
    op.create_index("ix_voice_outbound_calls_voice_call", "voice_outbound_calls", ["voice_call_id"])
    op.drop_constraint("ck_workflow_budget_kind", "workflow_budget_reservations", type_="check")
    op.create_check_constraint(
        "ck_workflow_budget_kind",
        "workflow_budget_reservations",
        "kind IN ('model_call', 'approver', 'child', 'step', 'phone_call')",
    )


def downgrade() -> None:
    op.execute("UPDATE workflow_budget_reservations SET kind = 'model_call' WHERE kind = 'phone_call'")
    op.drop_constraint("ck_workflow_budget_kind", "workflow_budget_reservations", type_="check")
    op.create_check_constraint(
        "ck_workflow_budget_kind",
        "workflow_budget_reservations",
        "kind IN ('model_call', 'approver', 'child', 'step')",
    )
    op.drop_index("ix_voice_outbound_calls_voice_call", table_name="voice_outbound_calls")
    op.drop_index("ix_voice_outbound_calls_open", table_name="voice_outbound_calls")
    op.drop_index("ix_voice_outbound_calls_created", table_name="voice_outbound_calls")
    op.drop_table("voice_outbound_calls")
