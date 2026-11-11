from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionClassification(Base):
    __tablename__ = "session_classification"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    scores: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    reasons: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    decision: Mapped[str] = mapped_column(String, nullable=False)
    thresholds_version: Mapped[int] = mapped_column(Integer, nullable=False)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    classified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    override_decision: Mapped[str | None] = mapped_column(String, nullable=True)
    override_by: Mapped[str | None] = mapped_column(String, nullable=True)
    override_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_restricted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("decision in ('normal', 'restricted', 'not_saved')", name="ck_session_classification_decision"),
        CheckConstraint(
            "override_decision is null or override_decision in ('normal', 'restricted', 'not_saved')",
            name="ck_session_classification_override",
        ),
        Index("ix_session_classification_decision", "decision"),
    )
