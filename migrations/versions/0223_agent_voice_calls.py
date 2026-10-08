"""Voice calls to agents: calls, transcripts, phone numbers, enrolment, agent voice settings.

Revision ID: 0223_agent_voice_calls
Revises: 0222_agent_scope_plugin_ids
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0223_agent_voice_calls"
down_revision: str | Sequence[str] | None = "0222_agent_scope_plugin_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False)


def _opt_ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    op.create_table(
        "voice_calls",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("caller_user_id", sa.String(), nullable=False),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("twilio_call_sid", sa.String(), nullable=True),
        sa.Column("caller_number", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("end_reason", sa.String(), nullable=True),
        sa.Column("artifact_id", sa.String(), nullable=True),
        sa.Column("artifact_version", sa.Integer(), nullable=True),
        sa.Column("artifact_sha256", sa.String(), nullable=True),
        sa.Column("config_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("allowance_seconds", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("consumed_seconds", sa.Integer(), nullable=True),
        _ts("started_at"),
        _opt_ts("connected_at"),
        _opt_ts("ended_at"),
        sa.Column(
            "provider_usage",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("reconciled_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("twilio_minutes", sa.Integer(), nullable=True),
        sa.Column("chat_session_id", sa.String(), nullable=True),
        sa.Column("lease_owner", sa.String(), nullable=True),
        sa.Column("lease_token", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        _opt_ts("lease_expires_at"),
        _opt_ts("post_end_done_at"),
        sa.Column("twilio_hangup_pending", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _opt_ts("reported_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("channel IN ('browser', 'phone')", name="ck_voice_calls_channel"),
        sa.CheckConstraint(
            "state IN ('ringing', 'connected', 'ended', 'failed', 'rejected')", name="ck_voice_calls_state"
        ),
        sa.UniqueConstraint("twilio_call_sid", name="uq_voice_calls_twilio_call_sid"),
    )
    op.create_index(
        "ix_voice_calls_active",
        "voice_calls",
        ["agent_id", "caller_user_id"],
        postgresql_where=sa.text("state IN ('ringing', 'connected')"),
    )
    op.create_index("ix_voice_calls_caller_started", "voice_calls", ["caller_user_id", sa.text("started_at DESC")])

    op.create_table(
        "voice_call_transcript_chunks",
        sa.Column("call_id", sa.String(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("interrupted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("call_id", "seq", name="pk_voice_call_transcript_chunks"),
        sa.CheckConstraint("speaker IN ('caller', 'agent')", name="ck_voice_call_transcript_chunks_speaker"),
    )

    op.create_table(
        "user_phone_numbers",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("e164", sa.String(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("e164", name="uq_user_phone_numbers_e164"),
    )
    op.create_index("ix_user_phone_numbers_user", "user_phone_numbers", ["user_id"])

    op.create_table(
        "phone_enrolment_challenges",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("e164", sa.String(), nullable=False),
        sa.Column("code_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _opt_ts("consumed_at"),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_phone_enrolment_challenges_user_created", "phone_enrolment_challenges", ["user_id", "created_at"]
    )

    op.create_table(
        "agent_voice_settings",
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("voice_name", sa.String(), nullable=True),
        sa.Column("language_hint", sa.String(), server_default=sa.text("'auto'"), nullable=False),
        sa.Column("twilio_number", sa.String(), nullable=True),
        _ts("updated_at"),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("agent_id"),
        sa.CheckConstraint("language_hint IN ('auto', 'cs', 'en')", name="ck_agent_voice_settings_language_hint"),
        sa.UniqueConstraint("twilio_number", name="uq_agent_voice_settings_twilio_number"),
    )

    op.create_table(
        "agent_instruction_artifacts",
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        _ts("bound_at"),
        sa.Column("bound_by", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("agent_id"),
    )


def downgrade() -> None:
    op.drop_table("agent_instruction_artifacts")
    op.drop_table("agent_voice_settings")
    op.drop_index("ix_phone_enrolment_challenges_user_created", table_name="phone_enrolment_challenges")
    op.drop_table("phone_enrolment_challenges")
    op.drop_index("ix_user_phone_numbers_user", table_name="user_phone_numbers")
    op.drop_table("user_phone_numbers")
    op.drop_table("voice_call_transcript_chunks")
    op.drop_index("ix_voice_calls_caller_started", table_name="voice_calls")
    op.drop_index("ix_voice_calls_active", table_name="voice_calls")
    op.drop_table("voice_calls")
