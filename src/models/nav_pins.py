from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

NAV_PIN_LIMIT = 12


class NavPin(Base):
    __tablename__ = "nav_pins"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    app_slug: Mapped[str] = mapped_column(String, nullable=False)
    tab_id: Mapped[str | None] = mapped_column(String, nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        Index("ix_nav_pins_user_id", "user_id"),
        Index("uq_nav_pins_user_target", "user_id", "kind", "app_slug", func.coalesce(tab_id, ""), unique=True),
        CheckConstraint("kind IN ('app', 'app_tab')", name="ck_nav_pins_kind"),
        CheckConstraint(
            "(kind = 'app' AND tab_id IS NULL) OR (kind = 'app_tab' AND tab_id IS NOT NULL)",
            name="ck_nav_pins_tab_matches_kind",
        ),
    )
