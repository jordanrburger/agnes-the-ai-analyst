from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DataAppDeployment(Base):
    __tablename__ = "data_app_deployments"
    __table_args__ = (
        sa.Index("ix_data_app_deployments_app_started", "app_id", sa.text("started_at DESC")),
        sa.CheckConstraint("approval_state IN ('draft', 'final')", name="ck_data_app_deployments_approval_state"),
    )

    id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    app_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    sha: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="")
    mode: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="prod")
    ref: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="")
    trigger: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="manual")
    triggered_by: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="")
    started_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    state: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="deploying")
    approval_state: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="draft")
    note: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    error: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="")
    deploy_check: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    log_tail: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    rollback_of: Mapped[str | None] = mapped_column(sa.String, nullable=True)
