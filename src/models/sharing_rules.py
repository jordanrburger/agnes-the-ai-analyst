from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentExchangePolicy(Base):
    __tablename__ = "agent_exchange_policies"
    __table_args__ = (
        CheckConstraint("accept_from IN ('everyone', 'listed')", name="ck_agent_exchange_policies_accept_from"),
        CheckConstraint("approval IN ('always', 'when_needed')", name="ck_agent_exchange_policies_approval"),
    )

    owner_user_id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    accept_from: Mapped[str] = mapped_column(String, server_default=text("'everyone'"), nullable=False)
    allowed_emails: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    consult_agent_ids: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    rules: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    approval: Mapped[str] = mapped_column(String, server_default=text("'always'"), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
