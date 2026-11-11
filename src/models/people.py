from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class JobDescription(Base):
    __tablename__ = "job_descriptions"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    responsibilities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")
    )
    help_counts_hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )


class HelpRecord(Base):
    __tablename__ = "help_records"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    helper_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    helped_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    what: Mapped[str] = mapped_column(String(120), nullable=False)
    ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'recorded'"))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("state IN ('recorded', 'confirmed', 'declined', 'hidden')", name="ck_help_records_state"),
        Index("ix_help_records_helped_recorded", "helped_user_id", "recorded_at"),
        Index("ix_help_records_helper_state", "helper_user_id", "state", "recorded_at"),
        Index("ix_help_records_session", "session_id"),
    )


class DirectoryCorrection(Base):
    __tablename__ = "directory_corrections"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    reporter_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    about_email: Mapped[str] = mapped_column(String, nullable=False)
    field: Mapped[str] = mapped_column(String, nullable=False)
    proposed: Mapped[str] = mapped_column(String(200), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'open'"))
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )

    __table_args__ = (
        CheckConstraint("field IN ('manager', 'unit', 'title', 'other')", name="ck_directory_corrections_field"),
        CheckConstraint("state IN ('open', 'applied', 'declined')", name="ck_directory_corrections_state"),
        Index("ix_directory_corrections_state_created", "state", "created_at"),
        Index("ix_directory_corrections_reporter_created", "reporter_user_id", "created_at"),
    )
