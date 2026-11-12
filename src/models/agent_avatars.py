from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentAvatar(Base):
    __tablename__ = "agent_avatars"

    agent_id: Mapped[str] = mapped_column(String, primary_key=True)
    colour: Mapped[str] = mapped_column(String, nullable=False)
    accessory: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'auto'"))
    basis: Mapped[str | None] = mapped_column(String, nullable=True)
    shape: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
