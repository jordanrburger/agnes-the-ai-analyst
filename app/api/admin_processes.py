"""Admin-triggered restart of Agnes's own processes.

``POST /api/admin/processes/restart`` records a request; it never restarts
anything itself. Every app process runs ``app.process_restart_watch`` and
restarts itself (graceful SIGTERM, then the container's restart policy) when
a request newer than its own start addresses one of its roles; the scheduler
polls ``GET .../restart-signal`` and acks through ``POST .../ack``. So the
process that serves this request is never stopped mid-response, and the API
gains no Docker or host privilege. Design:
``docs/superpowers/specs/2026-09-29-admin-process-restart-design.md``.

Postgres-only: on the frozen DuckDB app-state backend every route answers
the typed ``501 requires_postgres_backend``.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.process_restart import (
    COOLDOWN_SECONDS,
    TARGET_WORKER,
    TARGETS,
    WORKER_LANES,
    request_matches,
    supervisor_detected,
)
from src.repositories import RequiresPostgresBackend, process_restart_requests_repo, use_pg

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/processes", tags=["admin"])

Target = Literal["scheduler", "worker", "api", "gateway"]
Lane = Literal["heavy", "light", "extraction", "agent"]


def _pg_gate() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("process restart")


class RestartBody(BaseModel):
    target: Target
    lane: Lane | None = Field(default=None, description="Only with target=worker: restart only workers running it.")


class RestartAck(BaseModel):
    process_id: str
    roles: list[str] = []
    lanes: list[str] = []
    outcome: str
    acknowledged_at: str | None = None


class RestartRequestOut(BaseModel):
    id: int
    target: str
    lane: str | None
    requested_by: str
    requested_at: str | None
    acks: list[RestartAck]


class RestartCreated(BaseModel):
    request: RestartRequestOut
    affects_serving_process: bool = Field(
        description="True when the process that answered this call is itself a target and will restart."
    )


class ServingProcess(BaseModel):
    process_id: str
    roles: list[str]
    lanes: list[str]
    all_in_one: bool
    supervised: bool


class RestartList(BaseModel):
    requests: list[RestartRequestOut]
    this_process: ServingProcess
    targets: list[str]
    worker_lanes: list[str]
    cooldown_seconds: int


class RestartSignal(BaseModel):
    latest_id: int
    pending: RestartRequestOut | None


class AckBody(BaseModel):
    process_id: str = Field(min_length=1, max_length=200)
    roles: list[str] = Field(default_factory=list, max_length=8)
    lanes: list[str] = Field(default_factory=list, max_length=8)
    outcome: Literal["restarting", "skipped_unsupervised"]


class AckResult(BaseModel):
    ok: bool


def _serving_process() -> ServingProcess:
    from app.roles import Role, active_roles, is_all_in_one
    from app.worker.runtime import default_worker_id, selected_lanes

    roles = sorted(r.value for r in active_roles())
    lanes = list(selected_lanes()) if Role.WORKER in active_roles() else []
    return ServingProcess(
        process_id=default_worker_id(),
        roles=roles,
        lanes=lanes,
        all_in_one=is_all_in_one(),
        supervised=supervisor_detected(),
    )


def _clean_label(value: str) -> str:
    # Process ids and role/lane names come from the scheduler's own identity;
    # keep the stored ack to printable ASCII so the admin page renders it
    # verbatim.
    return "".join(ch for ch in value if 32 <= ord(ch) < 127)[:200]


@router.post("/restart", status_code=202, response_model=RestartCreated)
def request_restart(
    body: RestartBody,
    user: dict = Depends(require_admin),
    _pg: None = Depends(_pg_gate),
) -> Any:
    """Ask every process serving ``target`` to restart itself.

    Answers at once; the targeted processes restart one at a time through
    their normal graceful shutdown, each once the previous one is ready
    again or after five minutes if it is not (the scheduler within one
    tick). ``429 restart_cooldown`` when the same target was requested in
    the last two minutes.
    """
    if body.lane is not None and body.target != TARGET_WORKER:
        raise HTTPException(
            status_code=400, detail={"error": "lane_requires_worker", "message": "lane only applies to target=worker"}
        )
    row, retry_after = process_restart_requests_repo().create(
        target=body.target, lane=body.lane, requested_by=user.get("id") or "", cooldown_seconds=COOLDOWN_SECONDS
    )
    if row is None:
        raise HTTPException(
            status_code=429,
            headers={"Retry-After": str(retry_after)},
            detail={
                "error": "restart_cooldown",
                "message": f"A restart of {body.target} was requested less than {COOLDOWN_SECONDS}s ago.",
                "retry_after_seconds": retry_after,
            },
        )
    serving = _serving_process()
    affects = request_matches(body.target, body.lane, roles=serving.roles, lanes=serving.lanes)
    log_safe(
        user_id=user.get("id"),
        action="process.restart.request",
        resource=f"process:{body.target}",
        params={"target": body.target, "lane": body.lane, "request_id": row["id"], "affects_serving_process": affects},
        result="success",
    )
    logger.warning(
        "process restart requested: id=%s target=%s lane=%s by=%s", row["id"], body.target, body.lane, user.get("id")
    )
    return {"request": row, "affects_serving_process": affects}


@router.get("/restarts", response_model=RestartList)
def list_restarts(
    limit: int = Query(20, ge=1, le=100),
    _user: dict = Depends(require_admin),
    _pg: None = Depends(_pg_gate),
) -> Any:
    """Recent restart requests with each process's answer, newest first."""
    return {
        "requests": process_restart_requests_repo().list_recent(limit=limit),
        "this_process": _serving_process(),
        "targets": list(TARGETS),
        "worker_lanes": list(WORKER_LANES),
        "cooldown_seconds": COOLDOWN_SECONDS,
    }


@router.get("/restart-signal", response_model=RestartSignal)
def restart_signal(
    target: Target = Query(...),
    after: int = Query(0, ge=0),
    _user: dict = Depends(require_admin),
    _pg: None = Depends(_pg_gate),
) -> Any:
    """The scheduler's poll: the newest request for ``target`` after
    ``after`` (its baseline), plus the newest id overall for a first
    baseline."""
    repo = process_restart_requests_repo()
    return {"latest_id": repo.latest_id(), "pending": repo.latest_for_target(target, after_id=after)}


@router.post("/restarts/{request_id}/ack", response_model=AckResult)
def ack_restart(
    request_id: int,
    body: AckBody,
    _user: dict = Depends(require_admin),
    _pg: None = Depends(_pg_gate),
) -> Any:
    """Record a process's answer to a request (used by the scheduler, which
    has no database connection of its own)."""
    entry = {
        "process_id": _clean_label(body.process_id),
        "roles": [_clean_label(r)[:32] for r in body.roles],
        "lanes": [_clean_label(la)[:32] for la in body.lanes],
        "outcome": body.outcome,
    }
    if not process_restart_requests_repo().ack(request_id, entry):
        raise HTTPException(status_code=404, detail="restart request not found")
    return {"ok": True}
