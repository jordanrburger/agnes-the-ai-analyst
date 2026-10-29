from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class MCPSourceInstructions(Base):
    __tablename__ = "mcp_source_instructions"

    source_id: Mapped[str] = mapped_column(String, ForeignKey("mcp_sources.id", ondelete="CASCADE"), nullable=False)
    received_text: Mapped[str] = mapped_column(Text, nullable=False)
    received_sha: Mapped[str] = mapped_column(String, nullable=False)
    received_chars: Mapped[int] = mapped_column(Integer, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approved_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (PrimaryKeyConstraint("source_id", name="pk_mcp_source_instructions"),)
