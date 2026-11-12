from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

OpsExportState = Literal["disabled", "not_configured", "paused", "failing", "ok", "pending"]


class OpsExportTableStatus(BaseModel):
    status: str | None = None
    last_success_at: str | None = None
    rows: int | None = None
    step: str | None = None
    error_class: str | None = None
    http_status: int | None = None


class OpsExportStatus(BaseModel):
    enabled: bool
    state: OpsExportState
    provisioned_at: datetime | None
    endpoint_host: str | None
    bucket: str | None
    project_id: str | None
    instance: str | None
    token_set: bool
    include_recent: bool
    interval_hours: int
    window_days: int
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error_class: str | None
    consecutive_failures: int
    paused: bool
    next_due_at: datetime | None
    tables: dict[str, OpsExportTableStatus]


class OpsExportSetupBody(BaseModel):
    endpoint: str = Field(min_length=1, max_length=200)
    bucket: str = Field(min_length=1, max_length=120)
    instance_slug: str = Field(min_length=1, max_length=63)
    project_id: str = Field(default="", max_length=64)
    token: str = Field(min_length=1, max_length=512, repr=False)
    interval_hours: int | None = Field(default=None, ge=1, le=168)
    product_events: bool = False


class OpsExportSetupResult(BaseModel):
    enabled_by_provision: bool
    product_events_enabled_by_provision: bool = False
    job_id: str | None
    status: OpsExportStatus


class OpsExportTokenBody(BaseModel):
    value: str = Field(min_length=1, max_length=512, repr=False)


class OpsExportTokenPresence(BaseModel):
    has_value: bool


class OpsExportRunAccepted(BaseModel):
    job_id: str
