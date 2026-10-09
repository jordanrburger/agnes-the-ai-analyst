from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AdminQueueNotificationState(Base):
    __tablename__ = "admin_queue_notification_state"

    queue_key: Mapped[str] = mapped_column(String, primary_key=True)
    last_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    per_item_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminQueueBacklog(Base):
    __tablename__ = "admin_queue_backlog"

    queue_key: Mapped[str] = mapped_column(String, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, primary_key=True)
