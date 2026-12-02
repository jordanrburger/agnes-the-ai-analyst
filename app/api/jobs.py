"""REST surface for the wave-2B durable job queue (spec §3.3, Task 5).

Exposes the ``jobs`` table (``src/repositories/jobs.py`` / ``jobs_pg.py``,
routed through the ``jobs_repo()`` factory so both backends work
identically) for enqueueing and inspecting worker-runtime jobs:

  - ``POST /api/jobs``           — enqueue a job. 202 ``{"job": {...}}``.
  - ``GET  /api/jobs/{job_id}``  — fetch one job. 404 if unknown.
  - ``GET  /api/jobs``           — list jobs, optionally filtered by
    ``status``/``kind``, capped by ``limit``.

Gate: ``Depends(require_admin)`` on every endpoint — no special-casing for
the scheduler is needed here. ``get_current_user`` (``app/auth/dependencies.py``)
already resolves a valid ``SCHEDULER_API_TOKEN`` bearer into the synthetic
``scheduler@system.local`` user, which is a member of the ``Admin`` group
(``app/auth/scheduler_token.py``), so ``require_admin`` accepts it exactly
like a human admin's session token. This is the same dual-accept pattern
used by the existing scheduler-driven endpoints in ``app/api/admin.py``
(e.g. ``run-session-collector``) — none of them
special-case the token either.

Enqueueing validates ``kind`` against the process-wide ``JOB_KINDS``
registry (``app/worker/registry.py``), populated by
``register_all_kinds()`` (``app/worker/kinds.py``) before the worker loop
starts. The registry is intentionally NOT populated defensively here if
empty — in a test process that never ran the app lifespan, ``JOB_KINDS``
is empty by design, and the enqueue tests register their own fake kinds
via ``register_kind()`` before hitting this endpoint, exactly like the
worker-runtime tests do.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.dependencies import _get_db
from app.auth.super_admin import admin_reaches_private_content, reads_transcript_derived
from app.job_correlation import stamp_request_id
from src.repositories import audit_repo, jobs_repo
from src.repositories.agent_job_protocol_pg import DURABLE_AGENT_JOB_KIND
from src.brain_score.plan import JOB_KIND as BRAIN_SCORE_JOB_KIND
from src.corporate_memory.use_judge import JOB_KIND as MEMORY_USE_JUDGE_JOB_KIND
from src.route_compare import JOB_KIND as ROUTE_COMPARE_JOB_KIND

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

_MAX_LIST_LIMIT = 500

CONTENT_PAYLOAD_KEYS = frozenset({"prompt", "effective_input", "input", "result", "metadata"})
WITHHELD = "withheld"
PERSON_BOUND_JOB_KINDS = frozenset({"agent_response"})


class EnqueueJobRequest(BaseModel):
    kind: str
    payload: Dict[str, Any] = {}
    idempotency_key: Optional[str] = None


class JobRecord(BaseModel):
    """A ``jobs`` row as ``_serialize`` renders it — timestamp columns are
    already isoformatted strings."""

    id: str
    kind: str
    payload: Dict[str, Any] = {}
    status: str
    priority: int = 0
    run_after: Optional[str] = None
    attempts: int = 0
    max_attempts: int = 3
    lease_expires_at: Optional[str] = None
    leased_by: Optional[str] = None
    idempotency_key: Optional[str] = None
    error: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None


class JobEnvelope(BaseModel):
    """``GET /api/jobs/{job_id}``'s response shape."""

    job: JobRecord


def _audit(actor_id: str, action: str, resource: str, params: Optional[Dict[str, Any]] = None) -> None:
    try:
        audit_repo().log(user_id=actor_id, action=action, resource=resource, params=params)
    except Exception:
        logger.warning("audit log failed for %s/%s", action, resource)


def _same_person(value: Any, own: Any) -> bool:
    return str(value or "").strip().lower() == str(own or "").strip().lower()


def _chat_owner_email(chat_id: str) -> str | None:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(chat_id)
    return getattr(session, "user_email", None) if session is not None else None


def _refuse_foreign_target(job_payload: Dict[str, Any], user: dict) -> None:
    targets_self = _same_person(job_payload.get("owner_email"), user.get("email")) and (
        job_payload.get("owner_user_id") in (None, user.get("id"))
    )
    if job_payload.get("mode") == "continue":
        chat_id = str(job_payload.get("chat_id") or "")
        targets_self = bool(chat_id) and _same_person(_chat_owner_email(chat_id), user.get("email"))
        targets_self = targets_self and job_payload.get("owner_user_id") in (None, user.get("id"))
    if not targets_self:
        raise HTTPException(status_code=403, detail="super_admin_required")


def _visible_payload(payload: Dict[str, Any], reveal: bool) -> Dict[str, Any]:
    if reveal:
        return payload
    return {key: (WITHHELD if key in CONTENT_PAYLOAD_KEYS else value) for key, value in payload.items()}


def _serialize(row: Dict[str, Any], reveal: bool = True) -> Dict[str, Any]:
    """Render a repo job row for the API — ``payload_json`` (the DB column
    name, already decoded to a dict by the repo) surfaces as ``payload``
    to mirror the request field name; timestamp columns are isoformatted."""

    def _iso(v: Any) -> Optional[str]:
        return v.isoformat() if v is not None else None

    return {
        "id": row["id"],
        "kind": row["kind"],
        "payload": _visible_payload(row.get("payload_json") or {}, reveal),
        "status": row["status"],
        "priority": row.get("priority", 0),
        "run_after": _iso(row.get("run_after")),
        "attempts": row.get("attempts", 0),
        "max_attempts": row.get("max_attempts", 3),
        "lease_expires_at": _iso(row.get("lease_expires_at")),
        "leased_by": row.get("leased_by"),
        "idempotency_key": row.get("idempotency_key"),
        "error": row.get("error"),
        "created_at": _iso(row.get("created_at")),
        "started_at": _iso(row.get("started_at")),
        "finished_at": _iso(row.get("finished_at")),
    }


@router.post("", status_code=202)
async def enqueue_job(
    payload: EnqueueJobRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Enqueue a job. 400 unless ``kind`` is registered in ``JOB_KINDS`` or is a chat-bound kind
    (``CHAT_BOUND_JOB_KINDS``), which enqueues on any role and runs where chat runs.

    Dedup: passing an ``idempotency_key`` that matches an existing
    queued/running job of the caller returns that job unchanged instead of
    inserting a duplicate (see ``JobsRepository.enqueue`` docstring).
    """
    from app.worker.registry import CHAT_BOUND_JOB_KINDS, JOB_KINDS

    from src.agents_managed import is_managed

    if isinstance(payload.payload, dict) and is_managed(payload.payload.get("agent_id")):
        raise HTTPException(status_code=400, detail="agent_managed: a managed copy of an agent cannot be started here")

    if payload.kind == DURABLE_AGENT_JOB_KIND:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{DURABLE_AGENT_JOB_KIND!r} jobs are created only with their run and binding; "
                "start an agent run through POST /api/v1/agents/{slug}/responses instead"
            ),
        )
    if payload.kind == ROUTE_COMPARE_JOB_KIND:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{ROUTE_COMPARE_JOB_KIND!r} jobs spend money and are queued only by a super admin's confirmed "
                "POST /api/admin/telemetry/route-compare"
            ),
        )
    if payload.kind == BRAIN_SCORE_JOB_KIND:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{BRAIN_SCORE_JOB_KIND!r} jobs spend money and are queued only by an admin's confirmed "
                "POST /api/admin/brain-score/sets/{id}/runs"
            ),
        )
    if payload.kind == MEMORY_USE_JUDGE_JOB_KIND:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{MEMORY_USE_JUDGE_JOB_KIND!r} jobs spend money and are queued only by a super admin's confirmed "
                "POST /api/memory/use-report/judge"
            ),
        )
    if payload.kind not in JOB_KINDS and payload.kind not in CHAT_BOUND_JOB_KINDS:
        accepted = sorted(set(JOB_KINDS) | CHAT_BOUND_JOB_KINDS)
        raise HTTPException(
            status_code=400,
            detail=f"unknown_job_kind: {payload.kind!r}. Accepted kinds: {accepted}",
        )

    if payload.kind in PERSON_BOUND_JOB_KINDS and not admin_reaches_private_content(user, conn):
        _refuse_foreign_target(payload.payload, user)
    job = jobs_repo().enqueue(
        payload.kind,
        stamp_request_id(payload.payload),
        idempotency_key=payload.idempotency_key,
    )
    _audit(
        user["id"],
        "job.enqueue",
        f"job:{job['id']}",
        {"kind": payload.kind, "idempotency_key": payload.idempotency_key},
    )
    return {"job": _serialize(job, reads_transcript_derived(user, conn))}


@router.get("/{job_id}", response_model=JobEnvelope)
async def get_job(
    job_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    job = jobs_repo().get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job_not_found")
    return {"job": _serialize(job, reads_transcript_derived(user, conn))}


@router.get("")
async def list_jobs(
    status: Optional[str] = Query(None, description="Filter by job status (queued|running|done|failed)"),
    kind: Optional[str] = Query(None, description="Filter by job kind"),
    limit: int = Query(50, ge=1, le=_MAX_LIST_LIMIT, description="Max rows to return"),
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    rows = jobs_repo().list(status=status, kind=kind, limit=limit)
    reveal = reads_transcript_derived(user, conn)
    return {"jobs": [_serialize(r, reveal) for r in rows]}
