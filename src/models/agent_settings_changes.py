from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentSettingsChange(Base):
    __tablename__ = "agent_settings_changes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    origin: Mapped[str] = mapped_column(String, nullable=False)
    critical: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    patch: Mapped[dict] = mapped_column(JSONB, nullable=False)
    before: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('applying', 'applied', 'pending', 'declined', 'undone', 'failed', 'withdrawn')",
            name="ck_agent_settings_changes_status",
        ),
        CheckConstraint("origin IN ('person', 'agent')", name="ck_agent_settings_changes_origin"),
        Index("ix_agent_settings_changes_agent", "agent_id", "created_at"),
        Index("ix_agent_settings_changes_session", "session_id", "created_at"),
    )
