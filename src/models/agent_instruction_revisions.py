from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

REVISION_SOURCES: tuple[str, ...] = ("manual", "proposal", "rollback", "import")


class AgentInstructionRevision(Base):
    __tablename__ = "agent_instruction_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    previous_revision_id: Mapped[str | None] = mapped_column(String, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    restored_from_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            f"source IN ({', '.join(repr(s) for s in REVISION_SOURCES)})",
            name="ck_agent_instruction_revisions_source",
        ),
        Index("ix_agent_instruction_revisions_agent", "agent_id", "created_at"),
    )
