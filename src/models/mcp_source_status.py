from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class MCPSourceStatus(Base):
    __tablename__ = "mcp_source_status"

    source_id: Mapped[str] = mapped_column(String, ForeignKey("mcp_sources.id", ondelete="CASCADE"), nullable=False)
    created_by_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(String, nullable=True)
    funded_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    config_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    observations_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_phase: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error_class: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (PrimaryKeyConstraint("source_id", name="pk_mcp_source_status"),)
