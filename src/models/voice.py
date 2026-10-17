from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

CALL_CHANNELS = ("browser", "phone")
CALL_STATES = ("ringing", "connected", "ended", "failed", "rejected")
ACTIVE_CALL_STATES = ("ringing", "connected")
TRANSCRIPT_SPEAKERS = ("caller", "agent")
LANGUAGE_HINTS = ("auto", "cs", "en")
DTMF_FAILURE_KINDS = ("extension", "pin")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False)


def _opt_ts() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=True)


class VoiceCall(Base):
    __tablename__ = "voice_calls"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    caller_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    twilio_call_sid: Mapped[str | None] = mapped_column(String, nullable=True)
    caller_number: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False)
    end_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    artifact_id: Mapped[str | None] = mapped_column(String, nullable=True)
    artifact_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    artifact_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    allowance_seconds: Mapped[int] = mapped_column(Integer, server_default=sql_text("0"), nullable=False)
    consumed_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = _ts()
    connected_at: Mapped[datetime | None] = _opt_ts()
    ended_at: Mapped[datetime | None] = _opt_ts()
    provider_usage: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=sql_text("'{}'::jsonb"), nullable=False
    )
    estimated_cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    reconciled_cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    twilio_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chat_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_token: Mapped[int] = mapped_column(BigInteger, server_default=sql_text("0"), nullable=False)
    lease_expires_at: Mapped[datetime | None] = _opt_ts()
    post_end_done_at: Mapped[datetime | None] = _opt_ts()
    twilio_hangup_pending: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"), nullable=False)
    reported_at: Mapped[datetime | None] = _opt_ts()

    __table_args__ = (
        CheckConstraint(_in("channel", CALL_CHANNELS), name="ck_voice_calls_channel"),
        CheckConstraint(_in("state", CALL_STATES), name="ck_voice_calls_state"),
        UniqueConstraint("twilio_call_sid", name="uq_voice_calls_twilio_call_sid"),
        Index(
            "ix_voice_calls_active",
            "agent_id",
            "caller_user_id",
            postgresql_where=sql_text("state IN ('ringing', 'connected')"),
        ),
        Index("ix_voice_calls_caller_started", "caller_user_id", sql_text("started_at DESC")),
    )


class VoiceCallTranscriptChunk(Base):
    __tablename__ = "voice_call_transcript_chunks"

    call_id: Mapped[str] = mapped_column(String, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    interrupted: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"), nullable=False)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        PrimaryKeyConstraint("call_id", "seq", name="pk_voice_call_transcript_chunks"),
        CheckConstraint(_in("speaker", TRANSCRIPT_SPEAKERS), name="ck_voice_call_transcript_chunks_speaker"),
    )


class UserPhoneNumber(Base):
    __tablename__ = "user_phone_numbers"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    e164: Mapped[str] = mapped_column(String, nullable=False)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("e164", name="uq_user_phone_numbers_e164"),
        Index("ix_user_phone_numbers_user", "user_id"),
    )


class PhoneEnrolmentChallenge(Base):
    __tablename__ = "phone_enrolment_challenges"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    e164: Mapped[str] = mapped_column(String, nullable=False)
    code_hash: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, server_default=sql_text("0"), nullable=False)
    consumed_at: Mapped[datetime | None] = _opt_ts()
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (Index("ix_phone_enrolment_challenges_user_created", "user_id", "created_at"),)


class AgentVoiceSettings(Base):
    __tablename__ = "agent_voice_settings"

    agent_id: Mapped[str] = mapped_column(String, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"), nullable=False)
    voice_name: Mapped[str | None] = mapped_column(String, nullable=True)
    language_hint: Mapped[str] = mapped_column(String, server_default=sql_text("'auto'"), nullable=False)
    twilio_number: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = _ts()
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    require_pin: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("false"), nullable=False)

    __table_args__ = (
        CheckConstraint(_in("language_hint", LANGUAGE_HINTS), name="ck_agent_voice_settings_language_hint"),
        UniqueConstraint("twilio_number", name="uq_agent_voice_settings_twilio_number"),
    )


class AgentVoiceExtension(Base):
    __tablename__ = "agent_voice_extensions"

    extension: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    assigned_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("extension BETWEEN 1000 AND 9999", name="ck_agent_voice_extensions_range"),
        UniqueConstraint("agent_id", name="uq_agent_voice_extensions_agent"),
    )


class UserPhonePin(Base):
    __tablename__ = "user_phone_pins"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    pin_hash: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = _ts()
    locked_at: Mapped[datetime | None] = _opt_ts()


class VoiceDtmfFailure(Base):
    __tablename__ = "voice_dtmf_failures"

    call_sid: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, autoincrement=False)
    caller_number: Mapped[str | None] = mapped_column(String, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (
        PrimaryKeyConstraint("call_sid", "kind", "seq", name="pk_voice_dtmf_failures"),
        CheckConstraint(_in("kind", DTMF_FAILURE_KINDS), name="ck_voice_dtmf_failures_kind"),
        Index("ix_voice_dtmf_failures_kind_created", "kind", "created_at"),
        Index("ix_voice_dtmf_failures_caller_created", "caller_number", "kind", "created_at"),
        Index("ix_voice_dtmf_failures_user_created", "user_id", "kind", "created_at"),
    )


class AgentInstructionArtifact(Base):
    __tablename__ = "agent_instruction_artifacts"

    agent_id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    bound_at: Mapped[datetime] = _ts()
    bound_by: Mapped[str | None] = mapped_column(String, nullable=True)
