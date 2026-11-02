from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentHandoff(Base):
    __tablename__ = "agent_handoffs"
    __table_args__ = (
        CheckConstraint("origin IN ('chat', 'channel', 'unattended')", name="ck_agent_handoffs_origin"),
        CheckConstraint("state IN ('working', 'done', 'failed', 'cancelled')", name="ck_agent_handoffs_state"),
        Index("ix_agent_handoffs_from_agent", "from_agent_id", "created_at"),
        Index("ix_agent_handoffs_owner", "owner_user_id", "created_at"),
        Index("ix_agent_handoffs_working", "to_task_id", postgresql_where=text("state = 'working'")),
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
