from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

HOME_PIN_LIMIT = 8


class HomePin(Base):
    __tablename__ = "home_pins"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    query_name: Mapped[str] = mapped_column(String, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'artifact'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "artifact_id", "query_name", name="uq_home_pins_user_artifact_query"),
        Index("ix_home_pins_user_id", "user_id"),
        CheckConstraint("kind IN ('artifact', 'usage', 'metric', 'app')", name="ck_home_pins_kind"),
    )


class HomePinValue(Base):
    __tablename__ = "home_pin_values"

    pin_id: Mapped[str] = mapped_column(String, ForeignKey("home_pins.id", ondelete="CASCADE"), primary_key=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    previous: Mapped[float | None] = mapped_column(Float, nullable=True)
    period: Mapped[str | None] = mapped_column(String, nullable=True)
    target: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String, nullable=True)
    series: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    app_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str | None] = mapped_column(String, nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
