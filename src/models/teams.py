from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, PrimaryKeyConstraint, String, UniqueConstraint
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False)


class TeamsIdentity(Base):
    __tablename__ = "teams_identities"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String, nullable=False)
    aad_object_id: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    bound_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("tenant_id", "aad_object_id", name="uq_teams_identities_account"),)


class TeamsBindingCode(Base):
    __tablename__ = "teams_binding_codes"

    tenant_id: Mapped[str] = mapped_column(String, nullable=False)
    aad_object_id: Mapped[str] = mapped_column(String, nullable=False)
    code_hash: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issued_in_window: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "aad_object_id", name="pk_teams_binding_codes"),
        UniqueConstraint("code_hash", name="uq_teams_binding_codes_code_hash"),
    )


class TeamsThread(Base):
    __tablename__ = "teams_threads"

    chat_id: Mapped[str] = mapped_column(String, ForeignKey("chat_sessions.id", ondelete="CASCADE"), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String, nullable=False)
    user_email: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (Index("ix_teams_threads_conversation", "conversation_id"),)
