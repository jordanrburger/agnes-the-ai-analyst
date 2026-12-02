from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api import monitoring_models as models
from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user
from app.services import monitoring as service
from src.audit_helpers import log_safe
from src.monitoring.schemas import MonitoringRefused
from src.repositories.monitoring_pg import MonitoringConflict


def require_monitoring(request: Request, user: Any = Depends(get_current_user)) -> None:
    from src.monitoring.credentials import require_monitoring_credential

    service.require_enabled()
    require_monitoring_credential(request, user)


router = APIRouter(prefix="/api/v1/monitoring", tags=["monitoring"], dependencies=[Depends(require_monitoring)])


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContextInput(StrictInput):
    text: str = Field(default="", max_length=10_000)
    collection_ids: list[str] = Field(default_factory=list, max_length=20)
    artifact_ids: list[str] = Field(default_factory=list, max_length=20)


class CadenceInput(StrictInput):
    schedule: str = Field(default="daily 07:00", max_length=100)
    timezone: str = Field(default="UTC", max_length=100)


class SetInput(StrictInput):
    name: str = Field(min_length=1, max_length=200)
    scope: Literal["personal", "shared"] = "personal"
    group_ids: list[str] = Field(default_factory=list, max_length=100)
    agent_id: str | None = Field(default=None, max_length=200)
    context: ContextInput = Field(default_factory=ContextInput)
    cadence: CadenceInput = Field(default_factory=CadenceInput)
    enabled: bool = True


class SetUpdate(SetInput):
    revision: int = Field(ge=1)


class MetricSource(StrictInput):
    kind: Literal["metric"]
    metric_id: str = Field(min_length=1, max_length=500)


class ArtifactSource(StrictInput):
    kind: Literal["artifact"]
    artifact_id: str = Field(min_length=1, max_length=200)
    query_name: str = Field(min_length=1, max_length=200)


class IndicatorInput(StrictInput):
    name: str = Field(min_length=1, max_length=200)
    source: Annotated[MetricSource | ArtifactSource, Field(discriminator="kind")]
    position: int = Field(default=0, ge=0, le=1000)


class IndicatorUpdate(StrictInput):
    name: str = Field(min_length=1, max_length=200)
    source: Annotated[MetricSource | ArtifactSource | None, Field(discriminator="kind")] = None
    position: int = Field(default=0, ge=0, le=1000)
    revision: int = Field(ge=1, description="Parent set config_revision from GET /monitoring/sets/{set_id}.")


class SelectionInput(StrictInput):
    set_id: str | None = Field(default=None, max_length=200)
    indicator_id: str | None = Field(default=None, max_length=200)
    selected: bool

    @model_validator(mode="after")
    def one_target(self) -> SelectionInput:
        if bool(self.set_id) == bool(self.indicator_id):
            raise ValueError("Choose one indicator set or one indicator.")
        return self


class RevisionInput(StrictInput):
    attention_revision: int = Field(ge=1)


class SnoozeInput(RevisionInput):
    until: datetime


class DeliveryItem(RevisionInput):
    finding_id: str = Field(min_length=1, max_length=200)


class DeliveryInput(StrictInput):
    client_id: str = Field(default="default", min_length=1, max_length=100)
    findings: list[DeliveryItem] = Field(min_length=1, max_length=100)


class EvaluateInput(StrictInput):
    request_id: str | None = Field(default=None, min_length=1, max_length=200)


class SelectionOut(BaseModel):
    set_ids: list[str]
    indicator_ids: list[str]


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except MonitoringRefused as exc:
        raise HTTPException(exc.status, detail={"error": exc.code, "message": exc.message}) from None
    except MonitoringConflict as exc:
        raise HTTPException(
            409,
            detail={
                "error": str(exc),
                "current_revision": exc.current_revision,
                "message": "This record changed. Read it again before updating it.",
            },
        ) from None
    except ValueError as exc:
        raise HTTPException(422, detail={"error": "invalid_monitoring_request", "message": str(exc)}) from None


def _audit(user: Any, action: str, resource: str) -> None:
    log_safe(user_id=human_id(user), action=action, resource=f"monitoring:{resource}", result="success")


@router.get("/sets", response_model=models.MonitoringSetPageOut)
def list_sets(
    query: str = Query(default="", max_length=200),
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=200),
    user: Any = Depends(get_current_user),
):
    """List the indicator sets you may read."""
    return _call(service.list_sets, user, query, limit, cursor)


@router.get("/sets/{set_id}", response_model=models.MonitoringSetOut)
def get_set(set_id: str, user: Any = Depends(get_current_user)):
    """Read an indicator set and its sources."""
    return _call(service.get_set, set_id, user)


@router.post("/sets", response_model=models.MonitoringSetOut, status_code=201)
def create_set(body: SetInput, user: Any = Depends(get_current_user)):
    """Create a personal or shared indicator set."""
    result = _call(service.save_set, body.model_dump(), user)
    _audit(user, "monitoring.set_saved", result["id"])
    return result


@router.put("/sets/{set_id}", response_model=models.MonitoringSetOut)
def update_set(set_id: str, body: SetUpdate, user: Any = Depends(get_current_user)):
    """Replace an indicator set's settings after checking its revision."""
    result = _call(service.save_set, body.model_dump(exclude={"revision"}), user, set_id=set_id, revision=body.revision)
    _audit(user, "monitoring.set_saved", set_id)
    return result


@router.delete("/sets/{set_id}", status_code=204, response_class=Response, response_model=None)
def delete_set(set_id: str, user: Any = Depends(get_current_user)):
    """Delete an indicator set you manage."""
    _call(service.delete_set, set_id, user)
    _audit(user, "monitoring.set_deleted", set_id)
    return Response(status_code=204)


@router.post("/sets/{set_id}/indicators", response_model=models.MonitoringIndicatorOut, status_code=201)
def create_indicator(set_id: str, body: IndicatorInput, request: Request, user: Any = Depends(get_current_user)):
    """Add a metric or artifact number to an indicator set."""
    result = _call(service.save_indicator, set_id, body.model_dump(), user, request=request)
    _audit(user, "monitoring.indicator_saved", result["id"])
    return result


@router.put("/sets/{set_id}/indicators/{indicator_id}", response_model=models.MonitoringIndicatorOut)
def update_indicator(
    set_id: str, indicator_id: str, body: IndicatorUpdate, request: Request, user: Any = Depends(get_current_user)
):
    """Replace an indicator's source using the parent set's current config_revision."""
    result = _call(
        service.save_indicator,
        set_id,
        body.model_dump(exclude={"revision"}),
        user,
        indicator_id=indicator_id,
        revision=body.revision,
        request=request,
    )
    _audit(user, "monitoring.indicator_saved", indicator_id)
    return result


@router.delete("/indicators/{indicator_id}", status_code=204, response_class=Response, response_model=None)
def delete_indicator(
    indicator_id: str,
    revision: int = Query(ge=1, description="Parent set config_revision from monitoring_set_get."),
    user: Any = Depends(get_current_user),
):
    """Remove an indicator you manage."""
    _call(service.delete_indicator, indicator_id, user, revision)
    _audit(user, "monitoring.indicator_deleted", indicator_id)
    return Response(status_code=204)


@router.get("/selection", response_model=SelectionOut)
def get_selection(user: Any = Depends(get_current_user)):
    """Read your indicator selection without changing it."""
    return _call(service.get_selection, user)


@router.put("/selection", response_model=SelectionOut)
def update_selection(body: SelectionInput, user: Any = Depends(get_current_user)):
    """Follow or stop following an indicator set or indicator."""
    result = _call(service.update_selection, user, body.model_dump())
    _audit(user, "monitoring.selection_changed", body.set_id or body.indicator_id or "")
    return result


@router.get("/brief", response_model=models.MonitoringBriefOut)
def brief(
    query: str = Query(default="", max_length=500),
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=200),
    client_id: str = Query(default="default", min_length=1, max_length=100),
    user: Any = Depends(get_current_user),
):
    """Read selected indicators and stored assessments, searching all selected names before pagination."""
    return _call(service.brief, user, limit, cursor, client_id, query)


@router.post("/sets/{set_id}/evaluate", response_model=models.MonitoringEnqueuedOut, status_code=202)
def evaluate(set_id: str, body: EvaluateInput, user: Any = Depends(get_current_user)):
    """Request a contextual evaluation without waiting for its result."""
    _call(service.get_set, set_id, user)
    from src.monitoring.runtime import enqueue_evaluation

    result = _call(enqueue_evaluation, set_id, user, request_id=body.request_id)
    _audit(user, "monitoring.evaluation_requested", set_id)
    return result


@router.get("/evaluations/{evaluation_id}", response_model=models.MonitoringEvaluationOut)
def get_evaluation(evaluation_id: str, user: Any = Depends(get_current_user)):
    """Read a stored evaluation with current access checked again."""
    return _call(service.get_evaluation, evaluation_id, user)


@router.get("/findings", response_model=models.MonitoringFindingPageOut)
def findings(
    set_id: str | None = Query(default=None, max_length=200),
    finding_id: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=200),
    user: Any = Depends(get_current_user),
):
    """List accessible findings without acknowledging or resolving them."""
    return _call(service.list_findings, user, set_id, limit, cursor, finding_id)


@router.post("/findings/{finding_id}/acknowledge", response_model=models.MonitoringFindingStateOut)
def acknowledge(finding_id: str, body: RevisionInput, user: Any = Depends(get_current_user)):
    """Acknowledge a revision without resolving the business situation."""
    result = _call(service.acknowledge, user, finding_id, body.attention_revision)
    _audit(user, "monitoring.finding_acknowledged", finding_id)
    return result


@router.put("/findings/{finding_id}/snooze", response_model=models.MonitoringFindingStateOut)
def snooze(finding_id: str, body: SnoozeInput, user: Any = Depends(get_current_user)):
    """Snooze a known revision until a future time."""
    result = _call(service.snooze, user, finding_id, body.attention_revision, body.until)
    _audit(user, "monitoring.finding_snoozed", finding_id)
    return result


@router.post("/deliveries", response_model=models.MonitoringDeliveryOut)
def delivered(body: DeliveryInput, user: Any = Depends(get_current_user)):
    """Record revisions shown to the person without acknowledging them."""
    result = _call(service.delivered, user, body.client_id, [item.model_dump() for item in body.findings])
    _audit(user, "monitoring.findings_delivered", body.client_id)
    return result
