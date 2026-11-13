from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AccountEmailChange(Base):
    __tablename__ = "account_email_changes"

    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    old_email: Mapped[str] = mapped_column(Text, nullable=False)
    new_email: Mapped[str] = mapped_column(Text, nullable=False)
    files_status: Mapped[str] = mapped_column(Text, nullable=False)
    files_report: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("files_status IN ('pending','done','partial')", name="ck_account_email_changes_files_status"),
    )
