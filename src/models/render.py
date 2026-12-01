"""Render jobs and their screenshot evidence (``render_jobs``, ``render_evidence``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, LargeBinary, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class RenderJob(Base):
    __tablename__ = "render_jobs"
    __table_args__ = (
        Index("ix_render_jobs_status_created", "status", "created_at"),
        Index("ix_render_jobs_caller", "caller_key", "created_at"),
        Index("ix_render_jobs_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    caller_key: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    principal: Mapped[Any] = mapped_column(JSONB, nullable=True)
    target_kind: Mapped[str] = mapped_column(Text, nullable=False)
    target_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    artifact_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    config: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"), nullable=False)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"), nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    report: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RenderEvidence(Base):
    __tablename__ = "render_evidence"

    job_id: Mapped[str] = mapped_column(Text, ForeignKey("render_jobs.id", ondelete="CASCADE"), primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)
    viewport: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    png: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class ArtifactPreview(Base):
    __tablename__ = "artifact_previews"
    __table_args__ = (Index("ix_artifact_previews_status_queued", "status", "queued_at"),)

    artifact_id: Mapped[str] = mapped_column(Text, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    version_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    lease_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cover_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data_mode: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_identity_user_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_snapshot_allowed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    data_tables: Mapped[Any] = mapped_column(JSONB, nullable=True)
    queries_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DataAppScreenshot(Base):
    __tablename__ = "data_app_screenshots"
    __table_args__ = (Index("ix_data_app_screenshots_status_created", "status", "created_at"),)

    app_id: Mapped[str] = mapped_column(Text, ForeignKey("data_apps.id", ondelete="CASCADE"), primary_key=True)
    deployment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    deployed_sha: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    run_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cover_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    authority: Mapped[Any] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
