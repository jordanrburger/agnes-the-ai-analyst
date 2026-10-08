from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentConnectionSignIn(Base):
    __tablename__ = "agent_connection_sign_ins"

    agent_id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(String, primary_key=True)
    mode: Mapped[str] = mapped_column(String, nullable=False)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    set_by: Mapped[str] = mapped_column(String, nullable=False)

    __table_args__ = (CheckConstraint("mode IN ('owner', 'owner_only')", name="ck_agent_connection_sign_ins_mode"),)
