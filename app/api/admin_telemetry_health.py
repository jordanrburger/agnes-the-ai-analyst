from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import reads_transcript_derived
from src.audit_helpers import log_safe
from src.session_telemetry import health
from src.session_telemetry.suggestions import assign_enabled

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-telemetry-health"])

Window = Literal["1h", "24h", "7d", "30d"]


class HealthPeriod(BaseModel):
    since: datetime
    until: datetime
    minutes: int


class HealthLedger(BaseModel):
    counting_since: datetime | None
    covers_period: bool
    flush_interval_seconds: int
    retention_days: int


class VerdictEvidence(BaseModel):
    code: str
    count: int
    text: str


class HealthVerdict(BaseModel):
    state: Literal["refusing", "missing_events", "near_limit", "ok"]
    loss_measured: bool
    headline: str
    detail: str
    evidence: list[VerdictEvidence]


class OutcomeCount(BaseModel):
    outcome: str
    requests: int
    share: float


class SignalCount(BaseModel):
    signal: str
    requests: int


class HealthRequests(BaseModel):
    total: int
    refused: int
    by_outcome: list[OutcomeCount]
    by_signal: list[SignalCount]


class HealthPoint(BaseModel):
    bucket: datetime
    outcomes: dict[str, int]
    utilisation: float
    wait_ms_max: int
    lock_waiters: int


class HeadroomThresholds(BaseModel):
    utilisation: float
    wait_ms: int
    minutes: int


class RequestRate(BaseModel):
    mean: float
    peak: int


class SlotUtilisation(BaseModel):
    peak: float
    peak_at: datetime | None


class HeadroomTiming(BaseModel):
    measured: int
    mean_ms: int | None
    p95_ms: int | None
    p95_over: bool
    max_ms: int | None


class HeadroomWeek(BaseModel):
    utilisation_peak: float
    wait_ms_max: int
    ingest_ms_max: int
    requests_per_minute_peak: int


class LockWaits(BaseModel):
    peak_waiters: int
    longest_ms: int
    minutes: int
    peak_at: datetime | None


class HealthHeadroom(BaseModel):
    slots_per_process: int
    wait_limit_ms: int
    thresholds: HeadroomThresholds
    requests_per_minute: RequestRate
    utilisation: SlotUtilisation
    hot_minutes: int
    busy_share: float
    lock_waits: LockWaits
    wait: HeadroomTiming
    ingest: HeadroomTiming
    week: HeadroomWeek


class FreshnessThresholds(BaseModel):
    overdue_seconds: int


class HealthFreshness(BaseModel):
    sessions_behind: int
    oldest_behind_received_at: datetime | None
    reports_current_until: datetime
    lag_seconds: int
    queued_jobs: int
    running_jobs: int
    overdue_seconds: int
    failed_jobs_in_period: int
    thresholds: FreshnessThresholds
    behind: bool


class RequiredGroup(BaseModel):
    name: str
    label: str | None = None
    found: bool
    members: int


class RequiredPerson(BaseModel):
    user_id: str
    email: str
    name: str | None = None
    last_telemetry_at: datetime | None = None


class RequiredCoverage(BaseModel):
    setting: str
    configured: bool
    groups: list[RequiredGroup]
    people: int
    sent: int
    never_sent: int
    quiet: int
    never_sent_people: list[RequiredPerson]
    quiet_people: list[RequiredPerson]


class SenderCounts(BaseModel):
    sent: int
    new_senders: int


class SuggestedAccount(BaseModel):
    user_id: str
    email: str
    name: str | None = None
    reason: Literal["email", "contractor", "name"]
    confidence: Literal["high", "low"]


class UnassignedIdentity(BaseModel):
    id: str
    kind: str
    value: str
    last_seen_at: datetime
    sessions: int
    hint_user_email: str | None = None
    hint_agnes_user: str | None = None
    suggestion: SuggestedAccount | None = None


class SessionsWithoutAccount(BaseModel):
    sessions_in_period: int
    sessions_total: int
    sessions_in_period_without_identity: int
    identities: list[UnassignedIdentity]
    assign: Literal["allowed", "needs_transcript_access"] | None = None


class RejectedToken(BaseModel):
    token_id: str | None
    token_name: str | None
    user_id: str | None
    user_email: str | None
    reason: str
    reason_text: str
    scheme: str | None
    user_agent: str | None
    user_agents: int
    requests: int
    first_seen_at: datetime
    last_seen_at: datetime


class RejectedReason(BaseModel):
    reason: str
    reason_text: str
    requests: int


class RejectedTokens(BaseModel):
    tokens: list[RejectedToken]
    by_reason: list[RejectedReason]
    identified_requests: int
    anonymous_requests: int


class HealthCoverage(BaseModel):
    required: RequiredCoverage
    senders: SenderCounts
    sessions_without_account: SessionsWithoutAccount
    rejected: RejectedTokens


class BlindSpot(BaseModel):
    title: str
    text: str


class TelemetryHealthResponse(BaseModel):
    window: Window
    generated_at: datetime
    period: HealthPeriod
    ledger: HealthLedger
    verdict: HealthVerdict
    requests: HealthRequests
    series: list[HealthPoint]
    headroom: HealthHeadroom
    freshness: HealthFreshness
    coverage: HealthCoverage
    blind_spots: list[BlindSpot]


def require_telemetry_health(user: dict = Depends(require_admin)) -> None:
    if not health.enabled():
        raise HTTPException(status_code=404, detail={"code": "telemetry_health_disabled"})


@router.get("/health", response_model=TelemetryHealthResponse, dependencies=[Depends(require_telemetry_health)])
def telemetry_health(
    window: Annotated[Window, Query()] = "24h",
    admin: dict = Depends(require_admin),
) -> dict:
    """Session telemetry health for one period: whether the OTLP receiver refused requests, how close its slots are to the limit, how far the usage reports are behind what was received, and who is covered. Every figure covers the same minutes (`period`) except `freshness`, which is the state now. `verdict.loss_measured` is false until event completeness is measured, so `ok` never means nothing was lost. While the telemetry_identity_assign switch is on, each identity under `coverage.sessions_without_account` carries a `suggestion` (an account its hint points at, never applied on its own) and `assign` says whether this admin may assign identities. Answers 404 while the telemetry health switch is off."""
    report = health.build_report(window)
    if assign_enabled():
        allowed = reads_transcript_derived(admin)
        report["coverage"]["sessions_without_account"]["assign"] = "allowed" if allowed else "needs_transcript_access"
    log_safe(
        user_id=admin["id"], action="telemetry.health.read", resource="telemetry:health", params={"window": window}
    )
    return report
