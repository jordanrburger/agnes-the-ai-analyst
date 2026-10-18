from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class UserMemorySetting(Base):
    __tablename__ = "user_memory_settings"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    mode: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (CheckConstraint("mode IN ('ask', 'auto', 'off')", name="ck_user_memory_settings_mode"),)
