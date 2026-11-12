from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, PrimaryKeyConstraint, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentHandoff(Base):
    __tablename__ = "agent_handoffs"
    __table_args__ = (
        CheckConstraint("origin IN ('chat', 'channel', 'unattended')", name="ck_agent_handoffs_origin"),
        CheckConstraint(
            "state IN ('awaiting_permission', 'working', 'done', 'failed', 'cancelled', 'denied')",
            name="ck_agent_handoffs_state",
        ),
        Index("ix_agent_handoffs_from_agent", "from_agent_id", "created_at"),
        Index("ix_agent_handoffs_owner", "owner_user_id", "created_at"),
        Index("ix_agent_handoffs_working", "to_task_id", postgresql_where=text("state = 'working'")),
        Index("ix_agent_handoffs_chain", "chain_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    from_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    to_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    origin: Mapped[str] = mapped_column(String, nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    parent_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    from_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    from_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    to_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    topic_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, server_default=text("'working'"), nullable=False)
    result_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    chain_id: Mapped[str | None] = mapped_column(String, nullable=True)
    chain_agent_ids: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    permission_message_id: Mapped[str | None] = mapped_column(String, nullable=True)


class AgentHandoffPermission(Base):
    __tablename__ = "agent_handoff_permissions"
    __table_args__ = (PrimaryKeyConstraint("owner_user_id", "from_agent_id", "to_agent_id"),)

    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    from_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    to_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    allowed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
