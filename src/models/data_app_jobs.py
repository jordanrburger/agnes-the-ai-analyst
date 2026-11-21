from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSON, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DataAppJob(Base):
    __tablename__ = "data_app_jobs"

    app_id: Mapped[str] = mapped_column(sa.String, sa.ForeignKey("data_apps.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(sa.String, primary_key=True)
    command: Mapped[str] = mapped_column(sa.Text, nullable=False)
    schedule: Mapped[str] = mapped_column(sa.String, nullable=False)
    timeout_s: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    position: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default=sa.text("0"))
    deployment_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    sha: Mapped[str] = mapped_column(sa.String, nullable=False, server_default=sa.text("''"))
    defined_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


class DataAppJobRun(Base):
    __tablename__ = "data_app_job_runs"
    __table_args__ = (
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'timed_out', 'lost')", name="ck_data_app_job_runs_status"
        ),
        sa.Index("ix_data_app_job_runs_app_job_started", "app_id", "job_name", sa.text("started_at DESC")),
        sa.Index(
            "uq_data_app_job_runs_one_running",
            "app_id",
            "job_name",
            unique=True,
            postgresql_where=sa.text("status = 'running'"),
        ),
    )

    id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    app_id: Mapped[str] = mapped_column(sa.String, sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    app_slug: Mapped[str] = mapped_column(sa.String, nullable=False)
    job_name: Mapped[str] = mapped_column(sa.String, nullable=False)
    deployment_id: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")
    )
    started_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(sa.String, nullable=False, server_default=sa.text("'running'"))
    exit_code: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    summary: Mapped[str] = mapped_column(sa.String, nullable=False, server_default=sa.text("''"))
    log_tail: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default=sa.text("''"))
    triggered_by: Mapped[str] = mapped_column(sa.String, nullable=False)
    container_name: Mapped[str] = mapped_column(sa.String, nullable=False)
    timeout_s: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    credential_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
