from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ConnectionAccessRequest(Base):
    __tablename__ = "connection_access_requests"
    __table_args__ = (
        Index("idx_connection_access_requests_status", "status"),
        Index(
            "uq_connection_access_requests_pending",
            "source_id",
            "requested_by",
            unique=True,
            postgresql_where=text("status IN ('pending', 'approving')"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(String, ForeignKey("mcp_sources.id", ondelete="CASCADE"), nullable=False)
    requested_by: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    granted_group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
