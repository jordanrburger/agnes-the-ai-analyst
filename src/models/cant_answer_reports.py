from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

MISSING_KINDS: tuple[str, ...] = ("data", "definition")
DESTINATION_KINDS: tuple[str, ...] = ("data_request", "semantic_feedback")


class CantAnswerReport(Base):
    __tablename__ = "cant_answer_reports"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    credential: Mapped[str] = mapped_column(String, nullable=False)
    surface: Mapped[str] = mapped_column(String, nullable=False)
    session_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    missing: Mapped[str] = mapped_column(String, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    what: Mapped[str] = mapped_column(Text, nullable=False)
    request_key: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    table_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    connector: Mapped[str | None] = mapped_column(String, nullable=True)
    sources: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    destination_kind: Mapped[str] = mapped_column(String, nullable=False)
    destination_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("missing IN ('data', 'definition')", name="ck_cant_answer_reports_missing"),
        CheckConstraint(
            "destination_kind IN ('data_request', 'semantic_feedback')", name="ck_cant_answer_reports_destination"
        ),
        Index("ix_cant_answer_reports_user_created", "user_id", "created_at"),
        Index("ix_cant_answer_reports_session", "session_id", "question_key"),
        Index("ix_cant_answer_reports_destination", "destination_kind", "destination_id"),
    )
