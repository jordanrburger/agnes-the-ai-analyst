from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field

from app.auth.super_admin import require_super_admin
from app.worker.registry import job_max_attempts
from connectors.llm.routing import routing_enabled
from src import route_compare
from src.audit_helpers import log_safe
from src.repositories import jobs_repo

router = APIRouter(prefix="/api/admin/telemetry", tags=["admin-telemetry"])

MODEL_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:@/-]*$"


def _require_model_routing() -> None:
    if not routing_enabled():
        raise HTTPException(status_code=404, detail={"code": "llm_model_routing_disabled", "message": "Not found"})


def _require_postgres() -> None:
    from src.repositories import llm_calls_repo, session_facets_repo

    llm_calls_repo()
    session_facets_repo()


class RouteCompareBody(BaseModel):
    purpose: str = Field(min_length=1, max_length=100, description="The purpose to compare, e.g. session_facets.")
    model: str = Field(max_length=200, pattern=MODEL_ID_PATTERN, description="The model to run the purpose on.")
    sample: int = Field(
        default=route_compare.DEFAULT_SAMPLE,
        ge=1,
        le=route_compare.MAX_SAMPLE,
        description="How many of the most recent stored answers to compare.",
    )
    confirm: bool = Field(default=False, description="True starts a real run, which spends money.")


class RouteCompareEstimate(BaseModel):
    purpose: str
    model: str
    approach: str
    billed_models: list[str]
    requested: int
    stored: int
    comparable: int
    skipped: dict[str, int]
    recorded_calls_30d: int
    recorded_cost_30d_usd: float
    recorded_per_call_usd: float | None
    estimated_per_call_usd: float | None
    estimated_cost_usd: float | None
    unpriced: bool
    notes: list[str]


class RouteCompareStarted(BaseModel):
    started: bool
    job_id: str | None
    deduped: bool
    estimate: RouteCompareEstimate


class RouteCompareRun(BaseModel):
    job_id: str
    status: str
    purpose: str | None
    model: str | None
    sample: int | None
    created_at: str | None
    started_at: str | None
    finished_at: str | None
    error: str | None
    result: dict[str, Any] | None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@router.post(
    "/route-compare",
    response_model=RouteCompareStarted,
    responses={202: {"description": "A real run was queued: follow it with GET /route-compare/{job_id}."}},
)
def start_route_compare(
    body: RouteCompareBody,
    response: Response,
    admin: dict = Depends(require_super_admin),
    _switch: None = Depends(_require_model_routing),
    _postgres: None = Depends(_require_postgres),
) -> dict[str, Any]:
    """Compare one LLM purpose's stored answers with the same purpose on another model, before routing it there.

    Without `confirm` it only prices the comparison and makes no model call. With `confirm: true` it queues a
    background run, answers 202 with the job id, and the run replays up to `sample` of the most recent stored
    answers on `model`, pinned whatever the routes say, then reports how often each compared field agrees, what
    the calls cost and which records disagreed. The calls are recorded in the LLM ledger under the purpose's
    workload with purpose `shadow_compare`. Super admin only, Postgres-backed instances only (typed 501
    otherwise), and `404 llm_model_routing_disabled` while the `llm_model_routing` switch is off. `422 unknown_purpose`
    names a purpose that cannot be compared; `409 nothing_to_compare` refuses to start a run with no comparable stored answer.
    """
    try:
        route_compare.check_purpose(body.purpose)
    except route_compare.PurposeRefused as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc
    estimate = route_compare.estimate(body.purpose, body.model, body.sample)
    job_id: str | None = None
    deduped = False
    if body.confirm:
        if not estimate["comparable"]:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "nothing_to_compare",
                    "message": f"no stored {body.purpose} answer can be compared yet, so nothing was started",
                },
            )
        job = jobs_repo().enqueue(
            route_compare.JOB_KIND,
            {"purpose": body.purpose, "model": body.model, "sample": body.sample},
            max_attempts=job_max_attempts(route_compare.JOB_KIND),
            idempotency_key=route_compare.idempotency_key(body.purpose, body.model, body.sample),
        )
        if job is None:
            raise HTTPException(status_code=503, detail={"code": "enqueue_failed", "message": "the run was not queued"})
        job_id = str(job["id"])
        deduped = bool(job.get("deduped"))
        response.status_code = 202
    log_safe(
        user_id=admin.get("id"),
        action="usage.route_compare",
        resource="route_compare",
        params={
            "purpose": body.purpose,
            "model": body.model,
            "sample": body.sample,
            "confirmed": body.confirm,
            "job_id": job_id,
            "deduped": deduped,
        },
        result="success",
    )
    return {"started": body.confirm, "job_id": job_id, "deduped": deduped, "estimate": estimate}


@router.get("/route-compare/{job_id}", response_model=RouteCompareRun)
def get_route_compare_run(
    job_id: str = Path(max_length=100),
    admin: dict = Depends(require_super_admin),
    _switch: None = Depends(_require_model_routing),
    _postgres: None = Depends(_require_postgres),
) -> dict[str, Any]:
    """The state and, once it is done, the result of one comparison run started by `POST /route-compare`.

    `result` carries the agreement per compared field, the conversations compared and skipped, the cost on the
    candidate model beside what the purpose recorded on the models that gave the stored answers, and the ids of
    the records that disagreed with the fields that differed. It holds no conversation text. Only a read of a
    finished run is audited, so waiting on a running one leaves no trail. Super admin only, Postgres-backed
    instances only, `404 llm_model_routing_disabled` while the switch is off and `404 route_compare_run_not_found`
    for an id that is not a comparison run.
    """
    job = jobs_repo().get(job_id)
    if job is None or job.get("kind") != route_compare.JOB_KIND:
        raise HTTPException(
            status_code=404, detail={"code": "route_compare_run_not_found", "message": "no comparison run has that id"}
        )
    if job["status"] in ("done", "failed"):
        log_safe(
            user_id=admin.get("id"),
            action="usage.route_compare_result",
            resource=f"job:{job['id']}",
            params={"status": job["status"]},
            result="success",
        )
    payload = job.get("payload_json") or {}
    return {
        "job_id": str(job["id"]),
        "status": job["status"],
        "purpose": payload.get("purpose"),
        "model": payload.get("model"),
        "sample": payload.get("sample"),
        "created_at": _iso(job.get("created_at")),
        "started_at": _iso(job.get("started_at")),
        "finished_at": _iso(job.get("finished_at")),
        "error": job.get("error"),
        "result": payload.get("result"),
    }
