from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

PREFERRED_LANGUAGES = ("cs", "en")
ARTIFACT_COMMENT_EMAILS = ("all", "mentions", "none")
APPROVAL_LEVELS = ("ask", "except_critical", "everything")
ARTIFACT_LIVE_CURSORS = ("visible", "hidden")


class UserPreference(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    language: Mapped[str | None] = mapped_column(String, nullable=True)
    artifact_comment_emails: Mapped[str | None] = mapped_column(String, nullable=True)
    approval_level: Mapped[str | None] = mapped_column(String, nullable=True)
    artifact_live_cursors: Mapped[str | None] = mapped_column(String, nullable=True)
    recent_opens_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recent_opens_cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    google_chat_notifications: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("true"), nullable=False)
    question_offers: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("true"), nullable=False)
    decision_offers: Mapped[bool] = mapped_column(Boolean, server_default=sql_text("true"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("language IN ('cs', 'en')", name="ck_user_preferences_language"),
        CheckConstraint(
            "artifact_comment_emails IN ('all', 'mentions', 'none')",
            name="ck_user_preferences_artifact_comment_emails",
        ),
        CheckConstraint(
            "approval_level IN ('ask', 'except_critical', 'everything')",
            name="ck_user_preferences_approval_level",
        ),
        CheckConstraint(
            "artifact_live_cursors IN ('visible', 'hidden')",
            name="ck_user_preferences_artifact_live_cursors",
        ),
        CheckConstraint(
            "recent_opens_retention_days IS NULL OR recent_opens_retention_days BETWEEN 1 AND 3650",
            name="ck_user_preferences_recent_opens_retention_days",
        ),
    )


class UserAgentApprovalLevel(Base):
    __tablename__ = "user_agent_approval_levels"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    level: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "agent_id", name="pk_user_agent_approval_levels"),
        CheckConstraint(
            "level IN ('ask', 'except_critical', 'everything')", name="ck_user_agent_approval_levels_level"
        ),
    )


class UserAgentAdminTools(Base):
    __tablename__ = "user_agent_admin_tools"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (PrimaryKeyConstraint("user_id", "agent_id", name="pk_user_agent_admin_tools"),)
