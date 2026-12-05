"""``web_journey_samples`` — client-side web-chat journey timings (#2951
phase 1).

PG-ONLY (A3 PG-first ratchet): this table lands after the DuckDB app-state
backend was frozen — no ``src/db.py`` step, no DuckDB repository sibling.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class WebJourneySample(Base):
    """One client-measured sample of a web-chat journey.

    No user id, no session id, no content — an admin reads aggregated
    p50/p75/p95 per ``journey`` (``src.repositories.web_journeys_pg``),
    never a single caller's timeline.
    """

    __tablename__ = "web_journey_samples"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    journey: Mapped[str] = mapped_column(String, nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    long_tasks: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    long_task_ms: Mapped[float] = mapped_column(Float, server_default=text("0"), nullable=False)
    layout_shift: Mapped[float] = mapped_column(Float, server_default=text("0"), nullable=False)

    __table_args__ = (
        Index("idx_web_journey_samples_journey_time", "journey", "recorded_at"),
        Index("idx_web_journey_samples_recorded", "recorded_at"),
    )


class WebEvent(Base):
    __tablename__ = "web_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    visit_id: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    path: Mapped[str] = mapped_column(String, nullable=False)
    route: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    detail: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    client_event_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("uq_web_events_client_event_id", "client_event_id", unique=True),
        Index("idx_web_events_recorded", "recorded_at"),
        Index("idx_web_events_kind_time", "kind", "recorded_at"),
        Index("idx_web_events_user_time", "user_id", "recorded_at"),
    )
