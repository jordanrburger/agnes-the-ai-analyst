from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

INSTRUCTION_STATES: tuple[str, ...] = ("active", "removed")
REVISION_ACTIONS: tuple[str, ...] = ("add", "update", "remove")
REVISION_SOURCES: tuple[str, ...] = ("chat", "web", "cli", "migration")

_NOW = sql_text("CURRENT_TIMESTAMP")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class StandingInstruction(Base):
    __tablename__ = "standing_instructions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    person_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    current_revision_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'active'"))
    shared_revision_id: Mapped[str | None] = mapped_column(String, nullable=True)
    legacy_rule_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(_in("status", INSTRUCTION_STATES), name="ck_standing_instructions_status"),
        Index("ix_standing_instructions_pair", "agent_id", "person_user_id", "status"),
    )


class StandingInstructionRevision(Base):
    __tablename__ = "standing_instruction_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    instruction_id: Mapped[str] = mapped_column(
        String, ForeignKey("standing_instructions.id", ondelete="CASCADE"), nullable=False
    )
    previous_revision_id: Mapped[str | None] = mapped_column(String, nullable=True)
    action: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    source_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    span_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    span_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    legacy_rule_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=_NOW)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("action", REVISION_ACTIONS), name="ck_standing_instruction_revisions_action"),
        CheckConstraint(_in("source", REVISION_SOURCES), name="ck_standing_instruction_revisions_source"),
        Index("ix_standing_instruction_revisions_instruction", "instruction_id", "created_at"),
        Index(
            "ix_standing_instruction_revisions_message",
            "source_session_id",
            "source_message_id",
            postgresql_where=sql_text("source_message_id IS NOT NULL"),
        ),
        Index(
            "uq_standing_instruction_revisions_legacy",
            "legacy_rule_id",
            unique=True,
            postgresql_where=sql_text("legacy_rule_id IS NOT NULL"),
        ),
    )
