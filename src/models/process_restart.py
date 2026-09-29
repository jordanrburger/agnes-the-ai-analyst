"""``process_restart_requests`` — admin-triggered restarts of Agnes's own
processes (design ``docs/superpowers/specs/2026-09-29-admin-process-restart-design.md``).

One row per request. ``id`` is the monotonic generation every process
compares against the baseline it read at start; ``acks`` collects one entry
per process that answered.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` step, no DuckDB repository sibling.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ProcessRestartRequest(Base):
    __tablename__ = "process_restart_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    target: Mapped[str] = mapped_column(String, nullable=False)
    lane: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_by: Mapped[str] = mapped_column(String, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    acks: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    __table_args__ = (Index("idx_process_restart_requests_target_time", "target", "requested_at"),)
