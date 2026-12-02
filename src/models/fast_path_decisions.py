from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base
from src.models.brain_testing import TestRunTagged


class FastPathDecision(TestRunTagged, Base):
    __tablename__ = "fast_path_decisions"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)
    turn_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    cutoff: Mapped[float | None] = mapped_column(Float, nullable=True)
    catch_target: Mapped[float | None] = mapped_column(Float, nullable=True)
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    skipped_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    head_version: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    language: Mapped[str | None] = mapped_column(String, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    analysed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    analysis_status: Mapped[str | None] = mapped_column(String, nullable=True)
    fast_signals: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    improved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proposal_ids: Mapped[Any | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (Index("ix_fast_path_decisions_decided", "decided_at"),)
