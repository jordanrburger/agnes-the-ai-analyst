from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentFlag(Base):
    __tablename__ = "agent_flags"
    __table_args__ = (
        sa.UniqueConstraint("agent_id", "flag_key", name="uq_agent_flags_agent_key"),
        sa.CheckConstraint("kind IN ('finding', 'action')", name="ck_agent_flags_kind"),
        sa.CheckConstraint(
            "(recipient_user_id IS NULL) <> (recipient_group_id IS NULL)", name="ck_agent_flags_one_recipient"
        ),
        sa.Index("ix_agent_flags_recipient_user", "recipient_user_id", "resolved_at"),
        sa.Index("ix_agent_flags_recipient_group", "recipient_group_id", "resolved_at"),
        sa.Index("ix_agent_flags_agent_open", "agent_id", "resolved_at"),
    )

    id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    flag_key: Mapped[str] = mapped_column(sa.String, nullable=False)
    kind: Mapped[str] = mapped_column(sa.String, nullable=False)
    title: Mapped[str] = mapped_column(sa.String, nullable=False)
    body: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    link: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    document_number: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    report: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    line: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    report_label: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    documents: Mapped[list | None] = mapped_column(postgresql.JSONB, nullable=True)
    amounts: Mapped[list | None] = mapped_column(postgresql.JSONB, nullable=True)
    check_label: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    period: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    blocks_close: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.text("false"), nullable=False)
    action_label: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    action_link: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    entity: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    entity_label: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    last_dismissal: Mapped[dict | None] = mapped_column(postgresql.JSONB, nullable=True)
    recipient_user_id: Mapped[str | None] = mapped_column(
        sa.String, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    recipient_group_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    raised_for_user_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    run_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    session_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    resolution: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    resolved_by_user_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
