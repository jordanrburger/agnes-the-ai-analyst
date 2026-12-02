from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

BINDING_STATES: tuple[str, ...] = ("active", "paused")
BATCH_STATES: tuple[str, ...] = ("claimed", "running", "done", "deferred")
INTENT_KINDS: tuple[str, ...] = ("message", "note", "digest")
INTENT_STATES: tuple[str, ...] = ("staged", "final", "dropped")
DESTINATION_STATES: tuple[str, ...] = ("pending", "sent", "uncertain", "skipped")
DIGEST_STATES: tuple[str, ...] = ("pending", "claimed", "delivered", "dropped")
SPEND_STATES: tuple[str, ...] = ("reserved", "settled", "unknown")
RULE_STATES: tuple[str, ...] = ("proposed", "active", "rejected", "applied")
RULE_ACTIONS: tuple[str, ...] = ("set", "remove")
DISPOSITION_VALUES: tuple[str, ...] = ("messaged", "digest", "unimportant", "inaccessible")
DIGEST_RUN_STATES: tuple[str, ...] = ("composing", "ready", "delivered", "empty")
NOTICE_KINDS: tuple[str, ...] = ("mention", "share")
NOTICE_STATES: tuple[str, ...] = ("open", "agent", "fallback", "cancelled")

_NOW = sql_text("CURRENT_TIMESTAMP")
_EMPTY_OBJECT = sql_text("'{}'::jsonb")
_EMPTY_ARRAY = sql_text("'[]'::jsonb")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class PersonalAgent(Base):
    __tablename__ = "personal_agents"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'active'"))
    checkpoint_position: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=sql_text("0"))
    paused_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    budget_notice_period: Mapped[str | None] = mapped_column(String, nullable=True)
    about: Mapped[str | None] = mapped_column(Text, nullable=True)
    merged_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(_in("state", BINDING_STATES), name="ck_personal_agents_state"),
        Index("idx_personal_agents_merged_agent", "merged_agent_id"),
    )


class PersonalAgentBatch(Base):
    __tablename__ = "personal_agent_batches"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    from_position: Mapped[int] = mapped_column(BigInteger, nullable=False)
    to_position: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_positions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_ARRAY)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'claimed'"))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    defer_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    dispositions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_OBJECT)
    read_deps: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_ARRAY)
    undecided_wakes: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("state", BATCH_STATES), name="ck_personal_agent_batches_state"),
        Index(
            "uq_personal_agent_batches_open",
            "user_id",
            unique=True,
            postgresql_where=sql_text("state IN ('claimed', 'running', 'deferred')"),
        ),
        Index("ix_personal_agent_batches_user_created", "user_id", "created_at"),
    )


class PersonalAgentIntent(Base):
    __tablename__ = "personal_agent_intents"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    batch_id: Mapped[str] = mapped_column(
        String, ForeignKey("personal_agent_batches.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    semantic_key: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_OBJECT)
    deps: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_ARRAY)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'staged'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(_in("kind", INTENT_KINDS), name="ck_personal_agent_intents_kind"),
        CheckConstraint(_in("state", INTENT_STATES), name="ck_personal_agent_intents_state"),
        UniqueConstraint("batch_id", "kind", "semantic_key", name="uq_personal_agent_intents_key"),
    )


class PersonalAgentOutbox(Base):
    __tablename__ = "personal_agent_outbox"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    intent_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("personal_agent_intents.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    digest_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("personal_agent_digests.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    importance: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'normal'"))
    inbox_state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'pending'"))
    slack_state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'pending'"))
    telegram_state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'pending'"))
    google_chat_state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'pending'"))
    target_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    target_client_msg_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(_in("inbox_state", DESTINATION_STATES), name="ck_personal_agent_outbox_inbox"),
        CheckConstraint(_in("slack_state", DESTINATION_STATES), name="ck_personal_agent_outbox_slack"),
        CheckConstraint(_in("telegram_state", DESTINATION_STATES), name="ck_personal_agent_outbox_telegram"),
        CheckConstraint(_in("google_chat_state", DESTINATION_STATES), name="ck_personal_agent_outbox_google_chat"),
        CheckConstraint(_in("importance", ("normal", "high")), name="ck_personal_agent_outbox_importance"),
        CheckConstraint(
            "(intent_id IS NOT NULL AND digest_id IS NULL) OR (intent_id IS NULL AND digest_id IS NOT NULL)",
            name="ck_personal_agent_outbox_origin",
        ),
        Index("ix_personal_agent_outbox_user_created", "user_id", "created_at"),
    )


class PersonalAgentDigestItem(Base):
    __tablename__ = "personal_agent_digest_items"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    intent_id: Mapped[str] = mapped_column(
        String, ForeignKey("personal_agent_intents.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    event_id: Mapped[str | None] = mapped_column(String, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    deps: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_ARRAY)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'pending'"))
    digest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(_in("state", DIGEST_STATES), name="ck_personal_agent_digest_items_state"),
        Index("ix_personal_agent_digest_items_user_state", "user_id", "state"),
    )


class PersonalAgentDigest(Base):
    __tablename__ = "personal_agent_digests"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    local_date: Mapped[date] = mapped_column(Date, nullable=False)
    timezone: Mapped[str] = mapped_column(String, nullable=False)
    cutoff_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'composing'"))
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("state", DIGEST_RUN_STATES), name="ck_personal_agent_digests_state"),
        UniqueConstraint("user_id", "local_date", name="uq_personal_agent_digests_day"),
    )


class PersonalAgentDisposition(Base):
    __tablename__ = "personal_agent_dispositions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    batch_id: Mapped[str] = mapped_column(String, nullable=False)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    disposition: Mapped[str] = mapped_column(String, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    digest_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint(_in("disposition", DISPOSITION_VALUES), name="ck_personal_agent_dispositions_value"),
        UniqueConstraint("batch_id", "event_id", name="uq_personal_agent_dispositions_event"),
        Index("ix_personal_agent_dispositions_user_event", "user_id", "event_id"),
        Index(
            "ix_personal_agent_dispositions_unclaimed",
            "user_id",
            postgresql_where=sql_text("digest_id IS NULL"),
        ),
    )


class PersonalAgentMissedReport(Base):
    __tablename__ = "personal_agent_missed_reports"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (UniqueConstraint("user_id", "event_id", name="uq_personal_agent_missed_reports_event"),)


class PersonalAgentNote(Base):
    __tablename__ = "personal_agent_notes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    intent_id: Mapped[str] = mapped_column(
        String, ForeignKey("personal_agent_intents.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    deps: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=_EMPTY_ARRAY)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (Index("ix_personal_agent_notes_user_created", "user_id", "created_at"),)


class PersonalAgentRule(Base):
    __tablename__ = "personal_agent_rules"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'active'"))
    action: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'set'"))
    replaces_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_personal_agent_rules_version"),
        CheckConstraint(_in("state", RULE_STATES), name="ck_personal_agent_rules_state"),
        CheckConstraint(_in("action", RULE_ACTIONS), name="ck_personal_agent_rules_action"),
        Index(
            "ix_personal_agent_rules_user_live",
            "user_id",
            postgresql_where=sql_text("superseded_at IS NULL AND state = 'active'"),
        ),
        Index("ix_personal_agent_rules_user_proposed", "user_id", postgresql_where=sql_text("state = 'proposed'")),
    )


class PersonalAgentSpend(Base):
    __tablename__ = "personal_agent_spend"

    attempt_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    batch_id: Mapped[str | None] = mapped_column(String, nullable=True)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    model: Mapped[str] = mapped_column(String, nullable=False)
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    actual_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'reserved'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("state", SPEND_STATES), name="ck_personal_agent_spend_state"),
        Index("ix_personal_agent_spend_user_period", "user_id", "period"),
    )


class PersonalAgentWakeStart(Base):
    __tablename__ = "personal_agent_wake_starts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    batch_id: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (Index("ix_personal_agent_wake_starts_user_started", "user_id", "started_at"),)


class PersonalAgentNotice(Base):
    __tablename__ = "personal_agent_notices"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    mention_id: Mapped[str | None] = mapped_column(String, nullable=True)
    level: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'open'"))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(_in("kind", NOTICE_KINDS), name="ck_personal_agent_notices_kind"),
        CheckConstraint(_in("state", NOTICE_STATES), name="ck_personal_agent_notices_state"),
        UniqueConstraint("user_id", "event_id", name="uq_personal_agent_notices_event"),
        Index("ix_personal_agent_notices_due", "due_at", postgresql_where=sql_text("state = 'open'")),
        Index("ix_personal_agent_notices_mention", "mention_id"),
    )
