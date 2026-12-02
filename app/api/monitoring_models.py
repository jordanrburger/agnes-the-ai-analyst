from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from src.monitoring.schemas import IndicatorAssessment


class MonitoringSourceOut(BaseModel):
    kind: Literal["metric", "artifact", "usage", "app"]
    app: str | None = None
    metric: str | None = None
    metric_id: str | None = None
    artifact_id: str | None = None
    query_name: str | None = None
    key: str | None = None
    home_pin_id: str | None = Field(default=None, validation_alias=AliasChoices("home_pin_id", "_home_pin_id"))
    stale_after_s: int | None = None


class MonitoringIndicatorOut(BaseModel):
    id: str
    set_id: str
    name: str
    source: MonitoringSourceOut
    position: int
    config_revision: int
    created_at: datetime
    updated_at: datetime


class MonitoringVerificationOut(BaseModel):
    status: str
    reason: str | None = None
    kind: str | None = None
    definition_approved: bool | None = None
    number_verified: bool | None = None
    metric_id: str | None = None
    metric_name: str | None = None
    approved_by_email: str | None = None
    certified_query_slug: str | None = None
    certified_query_title: str | None = None
    certified_by_email: str | None = None
    check_health: str | None = None
    last_check_at: str | None = None
    locked: bool | None = None
    behind: bool | None = None
    missing_columns: dict[str, list[str]] | None = None
    data_as_of: str | None = None
    expires_at: str | None = None
    checked_at: str | None = None
    result_id: str | None = None


class MonitoringSeriesPointOut(BaseModel):
    period: str
    value: float


class MonitoringObservationOut(BaseModel):
    indicator_id: str
    name: str
    source: MonitoringSourceOut
    status: Literal["ready", "stale", "unavailable"]
    value: float | None = None
    unit: str | None = None
    period: str | None = None
    previous: float | None = None
    target: float | None = None
    good: Literal["up", "down"] | None = None
    series: list[MonitoringSeriesPointOut] = Field(default_factory=list)
    refreshed_at: str | None = None
    verification: MonitoringVerificationOut | None = None
    evidence: list[str] = Field(default_factory=list)
    error: str | None = None


class MonitoringEvidenceOut(BaseModel):
    id: str
    kind: str
    title: str | None = None
    source: MonitoringSourceOut | None = None
    refreshed_at: str | None = None


class MonitoringAssessmentOut(IndicatorAssessment):
    model_config = ConfigDict(extra="ignore")


class MonitoringResultOut(BaseModel):
    summary: str
    observations: list[MonitoringObservationOut]
    assessments: list[MonitoringAssessmentOut]
    evidence: list[MonitoringEvidenceOut]
    evaluated_at: datetime
    agent_id: str


class MonitoringLastKnownOut(BaseModel):
    evaluated_at: datetime | None = None
    observations: list[MonitoringObservationOut]


class MonitoringEvaluationOut(BaseModel):
    id: str
    set_id: str
    status: Literal["queued", "running", "succeeded", "failed", "superseded", "cancelled"]
    config_revision: int
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_code: str | None = None
    result: MonitoringResultOut | None = None
    outdated: bool
    data_stale: bool
    last_known: MonitoringLastKnownOut | None = None


class MonitoringCapabilitiesOut(BaseModel):
    manage: bool
    evaluate: bool


class MonitoringContextOut(BaseModel):
    text: str = ""
    collection_ids: list[str] = Field(default_factory=list)
    artifact_ids: list[str] = Field(default_factory=list)


class MonitoringCadenceOut(BaseModel):
    schedule: str = "daily 07:00"
    timezone: str = "UTC"


class MonitoringSetOut(BaseModel):
    id: str
    name: str
    scope: Literal["personal", "shared"]
    owner_user_id: str
    group_ids: list[str]
    agent_id: str | None = None
    cadence: MonitoringCadenceOut
    context: MonitoringContextOut | None = None
    enabled: bool
    config_revision: int
    current_evaluation_id: str | None = None
    next_due_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    url: str
    capabilities: MonitoringCapabilitiesOut
    indicators: list[MonitoringIndicatorOut] = Field(default_factory=list)
    following_set: bool | None = None
    evaluation: MonitoringEvaluationOut | None = None
    latest_evaluation: MonitoringEvaluationOut | None = None


class MonitoringFindingOut(BaseModel):
    id: str
    set_id: str
    indicator_id: str
    evaluation_id: str
    status: Literal["open", "resolved"]
    version: int
    attention_revision: int
    headline: str
    explanation: str
    severity: str
    evidence: list[str]
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None
    acknowledged: bool | None = None
    snoozed: bool | None = None
    snoozed_until: datetime | None = None
    delivered: bool | None = None
    is_new: bool | None = Field(default=None, alias="new")


class MonitoringSetPageOut(BaseModel):
    data: list[MonitoringSetOut]
    total: int
    has_more: bool
    next_cursor: str | None


class MonitoringFindingPageOut(BaseModel):
    data: list[MonitoringFindingOut]
    total: int
    has_more: bool
    next_cursor: str | None


class MonitoringBriefOut(MonitoringSetPageOut):
    findings: list[MonitoringFindingOut]
    selected_count: int
    attention_count: int
    new_count: int
    origin: Literal["server"] = "server"


class MonitoringEnqueuedOut(BaseModel):
    evaluation_id: str
    job_id: str | None = None


class MonitoringFindingStateOut(BaseModel):
    user_id: str
    finding_id: str
    acknowledged_revision: int
    snoozed_revision: int | None = None
    snoozed_until: datetime | None = None
    updated_at: datetime


class MonitoringDeliveryOut(BaseModel):
    delivered: int
