"""SQLAlchemy models for the telemetry + observability cluster:
session_processor_state, user_observability_views, usage_events,
usage_session_summary, usage_tool_daily, usage_marketplace_item_daily,
usage_marketplace_item_window, usage_turns.

Mirrors src/db.py:200-208, 2885-2892, 721-789, 795-839 — except
``usage_turns``, which is POSTGRES-ONLY (A3 PG-first ratchet) and therefore
has no ``src/db.py`` counterpart to mirror at all.
"""

from __future__ import annotations

from datetime import date as _date
from datetime import datetime
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionProcessorState(Base):
    __tablename__ = "session_processor_state"

    processor_name: Mapped[str] = mapped_column(String, nullable=False)
    session_file: Mapped[str] = mapped_column(String, nullable=False)
    username: Mapped[str] = mapped_column(String, nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    items_extracted: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    file_hash: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (PrimaryKeyConstraint("processor_name", "session_file"),)


class UserObservabilityView(Base):
    __tablename__ = "user_observability_views"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    query_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_obs_views_user_name"),
        Index("idx_obs_views_user", "user_id", "created_at"),
    )


class UsageEvent(Base):
    __tablename__ = "usage_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    session_file: Mapped[str] = mapped_column(String, nullable=False)
    username: Mapped[str] = mapped_column(String, nullable=False)
    event_uuid: Mapped[str | None] = mapped_column(String, nullable=True)
    parent_uuid: Mapped[str | None] = mapped_column(String, nullable=True)
    event_type: Mapped[str] = mapped_column(String, nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String, nullable=True)
    skill_name: Mapped[str | None] = mapped_column(String, nullable=True)
    subagent_type: Mapped[str | None] = mapped_column(String, nullable=True)
    command_name: Mapped[str | None] = mapped_column(String, nullable=True)
    is_error: Mapped[bool] = mapped_column(Boolean, server_default=text("FALSE"), nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    ref_id: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    cwd: Mapped[str | None] = mapped_column(String, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processor_version: Mapped[int] = mapped_column(Integer, nullable=False)
    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    friction_tags: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("idx_usage_events_session", "session_id"),
        Index("idx_usage_events_user_time", "username", "occurred_at"),
        Index("idx_usage_events_tool", "tool_name"),
        Index("idx_usage_events_skill", "skill_name"),
        Index("idx_usage_events_ref", "source", "ref_id"),
        Index("idx_usage_events_user_id", "user_id"),
        Index("idx_usage_events_session_file", "session_file"),
        Index("idx_usage_events_occurred_at", "occurred_at"),
        Index("idx_usage_events_user_time_tool", "user_id", "occurred_at", postgresql_include=["tool_name"]),
    )


class UsageSessionSummary(Base):
    __tablename__ = "usage_session_summary"

    session_file: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    username: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wall_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_messages: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    assistant_messages: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    tool_calls: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    tool_errors: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    skill_invocations: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    subagent_dispatches: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    mcp_calls: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    slash_commands: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    distinct_tools: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    distinct_skills: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    primary_model: Mapped[str | None] = mapped_column(String, nullable=True)
    processor_version: Mapped[int] = mapped_column(Integer, nullable=False)
    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    # v105: first-ingest arrival stamp — the sessions browser windows on
    # this (anchor=uploaded). Nullable; the migration backfills.
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    origin: Mapped[str | None] = mapped_column(String, nullable=True)
    claude_account: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("idx_usage_session_started_file", "started_at", "session_file"),
        Index("idx_usage_session_session_id", "session_id"),
        Index("idx_usage_session_user_started", "user_id", "started_at"),
    )


class UsageTurn(Base):
    """One assistant turn's token usage — the grain ``usage_session_summary``
    does not have.

    POSTGRES-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
    discipline"): the table landed after the DuckDB app-state backend was
    frozen, so there is deliberately no ``src/db.py`` step and no DuckDB
    repository sibling. See ``migrations/versions/0094_usage_turns.py``.

    Why a row per turn rather than more columns on the session summary: a
    session's cost is not a single number once prompt caching is in play —
    the same session mixes models and mixes cheap cached re-reads with full
    priced input, and both the per-model and the cache split are only
    recoverable if they are stored at the grain they occur at. The summary
    stays the fast path for "how much in total"; this is the table any
    per-model or cache-aware breakdown reads.

    ``(session_file, turn_uuid)`` is UNIQUE because both writers are
    replay-safe by construction rather than by bookkeeping: the usage
    processor re-walks a whole session file whenever its hash changes, and
    the chat manager may retry a persist. The unique key turns "insert what
    you found" into an idempotent operation, so a re-process can never
    double-count a user's tokens.
    """

    __tablename__ = "usage_turns"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_file: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: ``users.id`` — NULL when the writer could not resolve one (a chat
    #: participant with no account row, a pre-v45 upload). Self-scoped reads
    #: filter on this column, so a NULL row is instance-wide-only by design.
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    surface: Mapped[str] = mapped_column(String, server_default=text("'claude_code'"), nullable=False)
    turn_uuid: Mapped[str] = mapped_column(String, nullable=False)
    parent_uuid: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    input_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    #: When the turn happened (the jsonl event timestamp / chat write time).
    #: Nullable: a turn whose source carries no timestamp is still worth
    #: counting all-time, it just cannot take part in a windowed read.
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processor_version: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    agent: Mapped[str | None] = mapped_column(String, nullable=True)
    long_prompt: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    prompts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        UniqueConstraint("session_file", "turn_uuid", name="uq_usage_turns_file_turn"),
        Index("idx_usage_turns_user_time", "user_id", "occurred_at"),
        Index("idx_usage_turns_turn_uuid", "turn_uuid"),
    )


class UsageTurnDay(Base):
    __tablename__ = "usage_turn_days"

    session_file: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    day: Mapped[_date | None] = mapped_column(Date, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    turns: Mapped[int] = mapped_column(BigInteger, nullable=False)
    placed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    long_prompt_input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    prompts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "session_file", "user_id", "day", "model", name="uq_usage_turn_days", postgresql_nulls_not_distinct=True
        ),
        Index("ix_usage_turn_days_unmodelled", "session_file", postgresql_where=text("model IS NULL")),
    )
    __mapper_args__: ClassVar[dict[str, Any]] = {"primary_key": [session_file, user_id, day, model]}


class UsageActivityRow(Base):
    __tablename__ = "usage_activity_rows"

    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    session: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True, server_default=text("''"))
    basis: Mapped[str] = mapped_column(Text, primary_key=True)
    turns: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    prompts: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_instant: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    in_range: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("session", "day", "model", "basis", name="pk_usage_activity_rows"),
        Index("ix_usage_activity_rows_stray", "day", postgresql_where=text("NOT in_range")),
        Index("ix_usage_activity_rows_user_day", "user_id", "day"),
    )


class UsageActivityDay(Base):
    __tablename__ = "usage_activity_days"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True, server_default=text("''"))
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    long_prompt_cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    prompts: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "day", "model", name="pk_usage_activity_days"),
        Index("ix_usage_activity_days_day", "day", "user_id"),
    )


class UsageActivityDaySession(Base):
    __tablename__ = "usage_activity_day_sessions"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    sessions: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "day", name="pk_usage_activity_day_sessions"),
        Index("ix_usage_activity_day_sessions_day", "day"),
    )


class UsageSessionDay(Base):
    __tablename__ = "usage_session_days"

    who: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    username: Mapped[str | None] = mapped_column(Text, nullable=True)
    active_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    wall_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    sessions: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    prompts: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    skill_invocations: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    calls: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    tool_errors: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    last_ended: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unattributed_prompts: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    unattributed_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))

    __table_args__ = (
        PrimaryKeyConstraint("who", "day", name="pk_usage_session_days"),
        Index("ix_usage_session_days_day", "day"),
    )


class UsageEventDay(Base):
    __tablename__ = "usage_event_days"

    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    who: Mapped[str] = mapped_column(Text, primary_key=True)
    events: Mapped[int] = mapped_column(BigInteger, nullable=False)
    skill_events: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("day", "who", name="pk_usage_event_days"),)


class UsageEventSkillDay(Base):
    __tablename__ = "usage_event_skill_days"

    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    skill_name: Mapped[str] = mapped_column(Text, primary_key=True)
    events: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("day", "skill_name", name="pk_usage_event_skill_days"),)


class UsageEventCount(Base):
    __tablename__ = "usage_event_counts"

    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    who: Mapped[str] = mapped_column(Text, primary_key=True)
    events: Mapped[int] = mapped_column(BigInteger, nullable=False)
    skill_events: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("day", "who", name="pk_usage_event_counts"),)


class UsageSkillEventCount(Base):
    __tablename__ = "usage_skill_event_counts"

    day: Mapped[_date] = mapped_column(Date, primary_key=True)
    skill_name: Mapped[str] = mapped_column(Text, primary_key=True)
    events: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (PrimaryKeyConstraint("day", "skill_name", name="pk_usage_skill_event_counts"),)


class UsageDaysPending(Base):
    __tablename__ = "usage_days_pending"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    session_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    day: Mapped[_date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_usage_days_pending"),
        Index("ix_usage_days_pending_key", "kind", "session_key", "day"),
    )


class UsageEventDayDelta(Base):
    __tablename__ = "usage_event_day_deltas"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    day: Mapped[_date] = mapped_column(Date, nullable=False)
    who: Mapped[str | None] = mapped_column(Text, nullable=True)
    skill_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    events: Mapped[int] = mapped_column(BigInteger, nullable=False)
    skill_events: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_usage_event_day_deltas"),
        CheckConstraint("(who IS NULL) <> (skill_name IS NULL)", name="ck_usage_event_day_deltas_one_key"),
    )


class UsageToolDaily(Base):
    __tablename__ = "usage_tool_daily"

    day: Mapped[_date] = mapped_column(Date, nullable=False)
    tool_name: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    invocations: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    distinct_users: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    distinct_sessions: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)

    __table_args__ = (PrimaryKeyConstraint("day", "tool_name", "source"),)


class UsageMarketplaceItemDaily(Base):
    __tablename__ = "usage_marketplace_item_daily"

    day: Mapped[_date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    parent_plugin: Mapped[str] = mapped_column(String, server_default=text("''"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    count: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    distinct_users: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("day", "source", "type", "parent_plugin", "name"),
        Index("idx_mid_lookup", "source", "type", "parent_plugin", "name"),
    )


class UsageMarketplaceItemWindow(Base):
    __tablename__ = "usage_marketplace_item_window"

    period_label: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    parent_plugin: Mapped[str] = mapped_column(String, server_default=text("''"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    invocations: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    distinct_users: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    refreshed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("period_label", "source", "type", "parent_plugin", "name"),
        Index("idx_miw_lookup", "period_label", "source", "type"),
    )
