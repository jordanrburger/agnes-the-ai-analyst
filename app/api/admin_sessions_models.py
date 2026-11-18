from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class SessionAvailability(BaseModel):
    available: bool
    reason: str | None = None


class SessionOutcomeAvailability(SessionAvailability):
    extraction_enabled: bool


class SessionOutcome(BaseModel):
    model_config = ConfigDict(extra="allow")

    succeeded: bool | None = None
    outcome_type: str | None = None
    failure_type: str | None = None
    category: str | None = None
    category_id: str | None = None
    confidence: float | None = None
    decided_by: str | None = None
    label: str | None = None
    summary: str | None = None
    source: str | None = None


class SessionAnnotation(BaseModel):
    session_file: str | None = None
    tags: list[str] = []
    note: str | None = None
    review_state: str | None = None
    rating: str | None = None
    updated_by: str | None = None
    updated_by_email: str | None = None
    updated_at: datetime | str | None = None
    created_at: datetime | str | None = None


class SessionCostModel(BaseModel):
    model: str | None = None
    priced_as: str | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None


class SessionRow(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_file: str | None = None
    session_id: str | None = None
    session_dir: str = ""
    username: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    uploaded_at: datetime | str | None = None
    active_seconds: float | None = None
    wall_seconds: float | None = None
    user_messages: int | None = None
    assistant_messages: int | None = None
    tool_calls: int | None = None
    tool_calls_total: int | None = None
    tool_errors: int | None = None
    skill_invocations: int | None = None
    subagent_dispatches: int | None = None
    mcp_calls: int | None = None
    slash_commands: int | None = None
    distinct_tools: int | None = None
    distinct_skills: int | None = None
    primary_model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_creation_tokens: int | None = None
    subagent_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None
    cost_basis: str | None = None
    priced_as: str | None = None
    cost_models: list[SessionCostModel] | None = None
    cache_accounting: str | None = None
    origin: str | None = None
    source: str | None = None
    client: str | None = None
    identity: str | None = None
    identity_id: str | None = None
    identity_kind: str | None = None
    sensitivity: str | None = None
    content_hidden: bool = False
    outcome: SessionOutcome | None = None
    annotation: SessionAnnotation | None = None
    match: str | None = None
    snippet: str | None = None
    match_role: str | None = None


class SessionListResponse(BaseModel):
    rows: list[SessionRow]
    outcomes: SessionOutcomeAvailability
    annotations: SessionAvailability
    total: int
    limit: int
    offset: int
    next_offset: int | None = None
    next_cursor: str | None = None


class SessionSearchReport(BaseModel):
    q: str
    candidates: int
    considered: int
    scanned: int
    scanned_bytes: int
    unreadable: int
    unsearched: int
    matched: int
    complete: bool
    stopped: list[str]


class SessionSearchResponse(BaseModel):
    rows: list[SessionRow]
    outcomes: SessionOutcomeAvailability
    annotations: SessionAvailability
    search: SessionSearchReport
    limit: int


class SessionDurationPercentiles(BaseModel):
    p50: float | None = None
    p95: float | None = None


class SessionTrendPoint(BaseModel):
    t: str
    sessions: int = 0
    measured_sessions: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    tokens: int | None = 0
    cost_usd: float | None = 0.0


class SessionTrend(BaseModel):
    bucket: str
    points: list[SessionTrendPoint]


class SessionFailingTool(BaseModel):
    tool_name: str
    invocations: int
    errors: int
    rate: float


class SessionKpisResponse(BaseModel):
    sessions_total: int
    distinct_users: int
    error_sessions: int
    tool_calls_total: int
    tool_errors_total: int
    tool_error_rate: float
    tokens_total: int | None = None
    cost_usd_total: float | None = None
    session_coverage: str
    measured_sessions: int
    unmeasured_sessions: int
    cost_basis: str | None = None
    default_priced_sessions: int
    per_model_sessions: int
    cache_accounting: str
    duration_seconds: SessionDurationPercentiles
    trend: SessionTrend
    failing_tools: list[SessionFailingTool]


class SessionFacetValue(BaseModel):
    value: str | None = None
    count: int


class SessionTagCount(BaseModel):
    tag: str
    count: int


class SessionFacetsResponse(BaseModel):
    users: list[SessionFacetValue]
    models: list[SessionFacetValue]
    sources: list[SessionFacetValue]
    tags: list[SessionTagCount]
    tags_read_failed: bool


class SessionSavedView(BaseModel):
    id: str | None = None
    name: str | None = None
    query: dict[str, Any] = {}
    created_at: datetime | str | None = None
    updated_at: datetime | str | None = None


class SessionSavedViewsResponse(BaseModel):
    views: list[SessionSavedView]
