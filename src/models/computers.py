"""Computers and their agent assignments (``computers``, ``computer_assignments``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class Computer(Base):
    __tablename__ = "computers"
    __table_args__ = (
        Index(
            "ux_computers_default_per_owner",
            "owner_user_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, server_default=text("'stopped'"), nullable=False)
    incus_name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    image: Mapped[str] = mapped_column(Text, nullable=False)
    cpus: Mapped[int | None] = mapped_column(Integer, nullable=True)
    memory_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    disk_gb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    access_token_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    allowed_origins: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    held_by_user_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    held_profile: Mapped[str | None] = mapped_column(Text, nullable=True)
    hand_request_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    hand_request_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    hand_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ComputerAssignment(Base):
    __tablename__ = "computer_assignments"

    agent_id: Mapped[str] = mapped_column(Text, primary_key=True)
    computer_id: Mapped[str] = mapped_column(Text, ForeignKey("computers.id", ondelete="CASCADE"), nullable=False)
    assigned_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class ComputerLogin(Base):
    __tablename__ = "computer_logins"
    __table_args__ = (
        UniqueConstraint("computer_id", "origin", "username", name="uq_computer_logins_site"),
        Index("ix_computer_logins_computer", "computer_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    computer_id: Mapped[str] = mapped_column(Text, ForeignKey("computers.id", ondelete="CASCADE"), nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    username: Mapped[str] = mapped_column(Text, nullable=False)
    secret_ref: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ComputerRecording(Base):
    __tablename__ = "computer_recordings"
    __table_args__ = (Index("ix_computer_recordings_computer", "computer_id", "started_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    computer_id: Mapped[str] = mapped_column(Text, ForeignKey("computers.id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, server_default=text("'recording'"), nullable=False)
    stop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    skill_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    skill_entity_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    test_status: Mapped[str] = mapped_column(Text, server_default=text("'none'"), nullable=False)
    test_report: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
