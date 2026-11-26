from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

SIGNAL_SEVERITIES = ("info", "warning", "critical")


class DataAppSignal(Base):
    __tablename__ = "data_app_signals"
    __table_args__ = (
        sa.CheckConstraint("severity IN ('info', 'warning', 'critical')", name="ck_data_app_signals_severity"),
        sa.Index("ix_data_app_signals_app_open", "app_id", "resolved_at"),
    )

    app_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    signal_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String, nullable=False)
    severity: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="warning")
    title: Mapped[str] = mapped_column(sa.String, nullable=False)
    body: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    tab_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)


class DataAppSignalFollow(Base):
    __tablename__ = "data_app_signal_follows"
    __table_args__ = (sa.Index("ix_data_app_signal_follows_app", "app_id"),)

    user_id: Mapped[str] = mapped_column(sa.String, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    kinds: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


class DataAppSignalReport(Base):
    __tablename__ = "data_app_signal_reports"

    app_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    reported_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    via: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="publish")
