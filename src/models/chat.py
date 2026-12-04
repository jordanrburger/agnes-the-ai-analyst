"""SQLAlchemy models for the cloud-chat cluster (DuckDB v70+ parity).

Mirrors:
  - chat_sessions              (src/db.py v68 base + v70 co-presence columns
                                 + v73 sandbox refs + v98 relay_protocol_version)
  - chat_messages              (src/db.py v68 base + v70 sender_email)
  - user_workdirs              (src/db.py v68)

The DuckDB side (DuckDB 1.5.x) cannot express two constraints that the
Postgres schema carries here, because PG has no such limitations:

  - ``chat_messages.session_id`` FK → ``chat_sessions.id`` with
    ``ON DELETE CASCADE``. On DuckDB the FK is a plain reference and
    ``ChatRepository.hard_delete_user_sessions`` deletes child messages
    by hand before the parent.

  - Per-surface partial unique indexes enforcing the Slack DM / thread
    uniqueness that ``ChatRepository.get_slack_dm_session`` /
    ``get_slack_thread_session`` enforce in application code on DuckDB:
      * one DM session per ``slack_channel_id`` WHERE ``surface='slack_dm'``

  - ``last_message_at`` / ``message_count`` can be UPDATEd directly on PG
    (the DuckDB 1.5.3 FK+index false-violation bug does not apply), so the
    PG repositories keep these columns current instead of deriving them at
    read time.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base
from src.models.brain_testing import TestRunTagged


class ChatSession(TestRunTagged, Base):
    """Per-session chat transcript header (v68)."""

    __tablename__ = "chat_sessions"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_email: Mapped[str] = mapped_column(String, nullable=False)
    surface: Mapped[str] = mapped_column(String, nullable=False)
    slack_channel_id: Mapped[str | None] = mapped_column(String, nullable=True)
    slack_thread_ts: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message_count: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, server_default=text("FALSE"), nullable=False)
    ephemeral: Mapped[bool] = mapped_column(Boolean, server_default=text("FALSE"), nullable=False)
    # Sandbox pause/resume refs (v73). Deliberately un-indexed — the DuckDB
    # sibling cannot index them (1.5.3 FK+index bug) and the paused-TTL
    # reaper scan is cheap at chat-session cardinality.
    sandbox_id: Mapped[str | None] = mapped_column(String, nullable=True)
    runner_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sandbox_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # v96: agent-as-API — which agent profile (if any) drove this session.
    # Deliberately unindexed — see the DuckDB _v94_to_v95 ART-index note;
    # this table already carries idx_chat_sessions_user.
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Relay protocol version of the runner these sandbox refs point at (v98,
    # Tier 1 restart-invariant reuse). NULL = unknown/legacy — see
    # app.chat.types.RELAY_PROTOCOL_VERSION's docstring for the full story.
    relay_protocol_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # v111: user-pinned conversations. NULL = not pinned; a timestamp records
    # when the pin happened so the history panel orders pins most-recent-first.
    # Deliberately un-indexed — the DuckDB sibling cannot index a column it
    # UPDATEs after chat_messages rows exist (1.5.3 FK+index bug), and pin state
    # is only read as part of one user's list (idx_chat_sessions_user covers it).
    pinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # 0145: which authoring builder this conversation belongs to, and what it
    # is building (today an `agents.id`). NULL for an ordinary conversation.
    # Un-indexed for the same reason as the columns above: every read of these
    # is already inside one user's rows, which idx_chat_sessions_user covers.
    profile: Mapped[str | None] = mapped_column(String, nullable=True)
    profile_subject_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Delegation-depth migration: the depth-1 delegation guard's durable input — 1 for a session
    # created as a delegate target, 0 otherwise. NULL = unknown (a pre-migration
    # agent-API row that could be a delegate child), which the guard refuses.
    delegation_depth: Mapped[int | None] = mapped_column(Integer, server_default=text("0"), nullable=True)
    memory_off: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"), nullable=True)
    # 0171: the server-owned binding of an `artifact-companion` conversation
    # — `{"artifact_id", "version", "agent_id"}` and nothing else (no rendered
    # prompt, no grant, no cached decision). NULL for every other session.
    # Un-indexed like its 0145 siblings: only ever read by session id.
    profile_context: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    origin: Mapped[str | None] = mapped_column(String, nullable=True)
    private_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    knowledge_repository_touched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shared_reads: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    model_provider: Mapped[str | None] = mapped_column(String, nullable=True)
    delegated_from: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_thread: Mapped[str | None] = mapped_column(String, nullable=True)
    thread_agent_post_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    thread_read_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    thread_segment_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    thread_segment_token_base: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    thread_posts_consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    thread_posts_consumed_id: Mapped[str | None] = mapped_column(String, nullable=True)
    thread_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    thread_created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    channel_thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    acting_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    brain_score_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    brain_score_attempt_id: Mapped[str | None] = mapped_column(String, nullable=True)
    initiator_user_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "(acting_user_id IS NULL) = (brain_score_run_id IS NULL) "
            "AND (acting_user_id IS NULL) = (brain_score_attempt_id IS NULL) "
            "AND (acting_user_id IS NULL) = (initiator_user_id IS NULL) "
            "AND (acting_user_id IS NULL OR (acting_user_id <> '' AND brain_score_run_id <> '' "
            "AND brain_score_attempt_id <> '' AND initiator_user_id <> ''))",
            name="ck_chat_sessions_scoring_binding_complete",
        ),
        Index("idx_chat_sessions_user", "user_email", "last_message_at"),
        Index("ix_chat_sessions_last_message", "last_message_at"),
        Index(
            "uq_chat_sessions_main_conversation",
            "user_email",
            "agent_id",
            unique=True,
            postgresql_where=text("agent_thread = 'main'"),
        ),
        Index(
            "uq_chat_sessions_channel_thread",
            "channel_thread_id",
            unique=True,
            postgresql_where=text("channel_thread_id IS NOT NULL AND archived = FALSE"),
        ),
        Index(
            "idx_chat_sessions_agent_threads",
            "user_email",
            "agent_id",
            postgresql_where=text("agent_thread IS NOT NULL"),
        ),
        # Partial unique indexes — the per-surface Slack uniqueness that the
        # DuckDB side enforces only in ChatRepository application code.
        Index(
            "uq_chat_sessions_slack_dm",
            "slack_channel_id",
            unique=True,
            postgresql_where=text("surface = 'slack_dm'"),
        ),
        Index(
            "uq_chat_sessions_slack_thread",
            "slack_channel_id",
            "slack_thread_ts",
            "user_email",
            unique=True,
            postgresql_where=text("surface = 'slack_thread'"),
        ),
    )


class AgentThreadPostReceipt(Base):
    __tablename__ = "agent_thread_post_receipts"

    producer_key: Mapped[str] = mapped_column(String, primary_key=True)
    producer_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    message_id: Mapped[str] = mapped_column(String, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    response: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("idx_agent_thread_post_receipts_producer", "producer_id"),)


class ChatMessage(TestRunTagged, Base):
    """Single chat message within a session (v68)."""

    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_calls: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    #: The turn's ordered [{type:'text'|'tool', …}] shape — what keeps prose
    #: and tool cards interleaved across a reload, with each tool entry
    #: carrying its own state/result/is_error. `tool_calls` above is its
    #: positionless projection. See app/chat/message_parts.py; DuckDB side is
    #: `_v122_to_v123`. NULL on a row written before schema v123.
    parts: Mapped[dict | list | None] = mapped_column(JSONB, nullable=True)
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Prompt-cache halves of the turn's usage (migration 0092). NULL on a
    #: row written before it, and on every row written by the frozen DuckDB
    #: app-state backend, which has no such column (A3: no new DuckDB
    #: schema step) — NULL means "not recorded", never "zero".
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cache_creation_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The turn's LLM latency, summed over its completions by the secret
    #: broker (migration 0117): completion count, total wall time, total
    #: time-to-first-byte. Same NULL-means-unrecorded rule as the two
    #: prompt-cache columns above.
    llm_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    llm_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    llm_ttfb_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    spend_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    sender_email: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The chat turn that produced this row — the same id `usage_turns.
    #: turn_uuid` and `llm_calls.turn_id` carry (migration 0117). Postgres-
    #: only (A3): the frozen DuckDB backend has no matching column and drops
    #: the value on write.
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The web client's own id for the submit this user row came from
    #: (migration 0133): what lets a tab that lost its socket mid-submit
    #: tell ITS row from another tab's identical prompt. Postgres-only
    #: (A3), same contract as `turn_id`; NULL for a row from a surface that
    #: has no such id.
    client_msg_id: Mapped[str | None] = mapped_column(String, nullable=True)
    sender_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    sender_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    copied_from_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_chat_messages_session", "session_id", "created_at"),
        Index("idx_chat_messages_turn", "turn_id"),
        # One row per web submit, durably (migration 0133): the coordination
        # claim on a submit id is an hour long and its process cache is
        # bounded, while a "Not sent" bubble can be resent any time later.
        Index(
            "uq_chat_messages_session_client_msg_id",
            "session_id",
            "client_msg_id",
            unique=True,
            postgresql_where=text("client_msg_id IS NOT NULL"),
        ),
    )


class UserWorkdir(Base):
    """Per-user workspace init markers (v68)."""

    __tablename__ = "user_workdirs"

    user_email: Mapped[str] = mapped_column(String, primary_key=True)
    last_init_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    marketplace_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    initial_workspace_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    agnes_version_at_init: Mapped[str | None] = mapped_column(String, nullable=True)


class ChatCapRefusal(Base):
    __tablename__ = "chat_cap_refusals"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    cap_usd: Mapped[float] = mapped_column(Float, nullable=False)
    spent_usd: Mapped[float] = mapped_column(Float, nullable=False)
    surface: Mapped[str | None] = mapped_column(String, nullable=True)
    harness: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("idx_chat_cap_refusals_created", "created_at"),
        Index("idx_chat_cap_refusals_user", "user_id"),
    )
