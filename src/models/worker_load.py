from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


def _count() -> Mapped[int]:
    return mapped_column(Integer, nullable=False, server_default=text("0"))


def _total() -> Mapped[int]:
    return mapped_column(BigInteger, nullable=False, server_default=text("0"))


def _ms() -> Mapped[float]:
    return mapped_column(Float, nullable=False, server_default=text("0"))


class WorkerRouteMinute(Base):
    __tablename__ = "worker_route_minutes"

    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    replica: Mapped[str] = mapped_column(String, primary_key=True)
    method: Mapped[str] = mapped_column(String, primary_key=True)
    route: Mapped[str] = mapped_column(String, primary_key=True)
    requests: Mapped[int] = _total()
    wall_ms_sum: Mapped[float] = _ms()
    wall_ms_max: Mapped[float] = _ms()
    loop_cpu_ms_sum: Mapped[float] = _ms()
    thread_cpu_ms_sum: Mapped[float] = _ms()
    cpu_ms_max: Mapped[float] = _ms()


class WorkerLoadMinute(Base):
    __tablename__ = "worker_load_minutes"

    minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    replica: Mapped[str] = mapped_column(String, primary_key=True)
    lag_samples: Mapped[int] = _count()
    lag_ms_sum: Mapped[float] = _ms()
    lag_ms_max: Mapped[float] = _ms()
    process_cpu_ms: Mapped[float] = _ms()
    loop_thread_cpu_ms: Mapped[float] = _ms()
    background_thread_cpu_ms: Mapped[float] = _ms()
    pool_acquires: Mapped[int] = _total()
    pool_waits: Mapped[int] = _total()
    pool_wait_ms_sum: Mapped[float] = _ms()
    pool_wait_ms_max: Mapped[float] = _ms()
    pool_timeouts: Mapped[int] = _count()
    pool_in_use_max: Mapped[int] = _count()
    pool_capacity: Mapped[int] = _count()
