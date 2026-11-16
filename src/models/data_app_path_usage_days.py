from __future__ import annotations

from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DataAppPathUsageDay(Base):
    __tablename__ = "data_app_path_usage_days"
    __table_args__ = (sa.Index("ix_data_app_path_usage_days_app_path", "app_id", "path"),)

    app_id: Mapped[str] = mapped_column(
        sa.String,
        sa.ForeignKey("data_apps.id", name="fk_data_app_path_usage_days_app_id", ondelete="CASCADE"),
        primary_key=True,
    )
    day: Mapped[date] = mapped_column(sa.Date, primary_key=True)
    user_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    path: Mapped[str] = mapped_column(sa.String, primary_key=True)
    opens: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("0"))
    named_opens: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("0"))
    named_last_opened_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_opened_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False)
