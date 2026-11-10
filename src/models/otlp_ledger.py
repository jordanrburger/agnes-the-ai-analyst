from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


def _count() -> Mapped[int]:
    return mapped_column(Integer, nullable=False, server_default=text("0"))


class OtlpOutcomeMinute(Base):
    __tablename__ = "otlp_outcome_minutes"

    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    replica: Mapped[str] = mapped_column(String, primary_key=True)
    signal: Mapped[str] = mapped_column(String, primary_key=True)
    outcome: Mapped[str] = mapped_column(String, primary_key=True)
    requests: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    wait_ms_sum: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    wait_ms_max: Mapped[int] = _count()
    busy_ms_sum: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    ingest_ms_sum: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    ingest_ms_max: Mapped[int] = _count()
    wait_h0: Mapped[int] = _count()
    wait_h1: Mapped[int] = _count()
    wait_h2: Mapped[int] = _count()
    wait_h3: Mapped[int] = _count()
    wait_h4: Mapped[int] = _count()
    wait_h5: Mapped[int] = _count()
    wait_h6: Mapped[int] = _count()
    wait_h7: Mapped[int] = _count()
    ingest_h0: Mapped[int] = _count()
    ingest_h1: Mapped[int] = _count()
    ingest_h2: Mapped[int] = _count()
    ingest_h3: Mapped[int] = _count()
    ingest_h4: Mapped[int] = _count()
    ingest_h5: Mapped[int] = _count()
    ingest_h6: Mapped[int] = _count()
    ingest_h7: Mapped[int] = _count()


class OtlpRejectedTokenMinute(Base):
    __tablename__ = "otlp_rejected_token_minutes"

    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    replica: Mapped[str] = mapped_column(String, primary_key=True)
    token_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    reason: Mapped[str] = mapped_column(String, primary_key=True)
    scheme: Mapped[str] = mapped_column(String, primary_key=True, server_default=text("''"))
    user_agent: Mapped[str] = mapped_column(String, primary_key=True, server_default=text("''"))
    requests: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))


class OtlpLockWaitMinute(Base):
    __tablename__ = "otlp_lock_wait_minutes"

    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    replica: Mapped[str] = mapped_column(String, primary_key=True)
    waiters_max: Mapped[int] = _count()
    longest_ms_max: Mapped[int] = _count()
