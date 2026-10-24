from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

PREFERRED_LANGUAGES = ("cs", "en")
ARTIFACT_COMMENT_EMAILS = ("all", "mentions", "none")


class UserPreference(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    language: Mapped[str | None] = mapped_column(String, nullable=True)
    artifact_comment_emails: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("language IN ('cs', 'en')", name="ck_user_preferences_language"),
        CheckConstraint(
            "artifact_comment_emails IN ('all', 'mentions', 'none')",
            name="ck_user_preferences_artifact_comment_emails",
        ),
    )
