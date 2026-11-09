from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class CopilotBackgroundRun(Base):
    __tablename__ = "copilot_background_runs"

    job_id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    parent_session_id: Mapped[str] = mapped_column(String, nullable=False)
    parent_turn_id: Mapped[str] = mapped_column(String, nullable=False)
    actor_user_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    invocation_id: Mapped[str] = mapped_column(String, nullable=False)
    goal_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    owner_gateway: Mapped[str] = mapped_column(String, nullable=False)
    owner_generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sandbox_id: Mapped[str] = mapped_column(String, nullable=False)
    runner_pid: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_executor_kind: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'native'"))
    limits: Mapped[dict] = mapped_column(JSONB, nullable=False)
    current_session_id: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    session_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    updates: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    stop_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("parent_session_id", "parent_turn_id", name="uq_copilot_background_parent_turn"),
        CheckConstraint("parent_executor_kind IN ('native', 'gateway')", name="ck_copilot_background_executor_kind"),
        CheckConstraint(
            "(parent_executor_kind='gateway' AND sandbox_id ~ '^copilot-gateway:[0-9a-f]{32}$') OR (parent_executor_kind='native' AND sandbox_id NOT LIKE 'copilot-gateway:%')",
            name="ck_copilot_background_executor_ref",
        ),
        CheckConstraint("goal_digest ~ '^[0-9a-f]{64}$'", name="ck_copilot_background_digest"),
        CheckConstraint(
            "jsonb_typeof(limits) = 'object' AND octet_length(limits::text) <= 4096",
            name="ck_copilot_background_limits",
        ),
        CheckConstraint(
            "jsonb_typeof(session_ids) = 'array' AND jsonb_array_length(session_ids) <= 32",
            name="ck_copilot_background_sessions",
        ),
        CheckConstraint(
            "jsonb_typeof(updates) = 'array' AND jsonb_array_length(updates) <= 32 AND octet_length(updates::text) <= 131072",
            name="ck_copilot_background_updates",
        ),
        Index("idx_copilot_background_parent", "parent_session_id", "created_at"),
        Index("idx_copilot_background_sessions", "session_ids", postgresql_using="gin"),
    )
