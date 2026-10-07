from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, PrimaryKeyConstraint, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class MCPSourceMemberAccess(Base):
    __tablename__ = "mcp_source_member_access"

    source_id: Mapped[str] = mapped_column(String, ForeignKey("mcp_sources.id", ondelete="CASCADE"), nullable=False)
    allow_writes: Mapped[bool] = mapped_column(Boolean, server_default=text("FALSE"), nullable=False)
    updated_by: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (PrimaryKeyConstraint("source_id", name="pk_mcp_source_member_access"),)
