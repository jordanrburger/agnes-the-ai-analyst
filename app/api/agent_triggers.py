"""Inbound agent triggers — signed webhooks that start an agent run.

Design: §C of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``
(which amends §6 of ``2026-09-09-agent-operations-surface-design.md``: the
secret is stored ENCRYPTED, not hashed, and the fire URL is keyed on the
trigger id, not the slug).

Two routers:

- ``router`` — owner-scoped management under ``/api/v1/agents/{slug}/triggers``:
  list / create / update / delete / rotate-secret / deliveries. Same auth
  posture as schedules (``app/api/agent_schedules.py``): every write needs an
  interactive session token (a PAT, including the agent's own, can never
  arm an unattended entry point for itself); the two reads also accept a
  user PAT. Another owner's agent is a ``404``, never a ``403``.
- ``public_router`` — ``POST /api/v1/triggers/{trigger_id}/fire``. No session
  auth at all: the caller is an external system, and admission is the
  delivery's HMAC signature under THIS trigger's secret. Gated by
  ``agents.inbound_triggers.enabled`` (default off) — while off, every id
  answers the same ``404`` an unknown id does, so the flag state is not an
  oracle. The route never returns the agent's answer: the sender is not
  necessarily entitled to what the run touches; it gets a ``run_id``.

Fire order (spec §C): flag → trigger exists & enabled → body cap (413) →
signature (401) → timestamp window (401) → event filter (202 ignored) →
dedupe (202 duplicate) → per-trigger rate limit (429) → render → enqueue
(202 accepted). Dispatch mirrors a schedule tick: enqueue ``agent_response``
as the agent OWNER, then open the ``agent_runs`` row
(``trigger_kind="webhook"``, ``trigger_ref=<trigger id>``).

Postgres-only (A3): on the DuckDB app-state backend the repository factory
raises ``RequiresPostgresBackend`` → typed ``501``.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import exc as sa_exc

from app.auth.access import require_agent_profiles_enabled
from app.auth.client_ip import trusted_client_ip
from app.auth.dependencies import require_session_or_user_pat, require_session_token
from app.auth.human_witnessed import deny_non_human
from app.auth.public_url import public_base_url
from app.chat import agent_jobs
from app.worker.registry import job_max_attempts
from app.instance_config import get_instance_brand_short
from src import agent_triggers as core
from src.audit_helpers import log_safe
from src.repositories import agent_runs_repo, agent_triggers_repo, agents_repo, jobs_repo, use_pg, users_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agent-triggers"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

#: Deliberately no router-level dependency: the sender is an external
#: system, and the flag check happens inside the handler so a disabled
#: feature answers byte-for-byte like an unknown trigger.
public_router = APIRouter(prefix="/api/v1/triggers", tags=["agent-triggers"])

#: Same ceiling rationale as schedules: unattended fan-out needs one.
MAX_TRIGGERS_PER_AGENT = 20
MAX_RATE_LIMIT_PER_HOUR = 10_000
_DEFAULT_RATE_LIMIT_PER_HOUR = 60
_MAX_DELIVERIES_PAGE = 200

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_JOB_KIND = "agent_response"
#: A delivery's status while its claim is held but its job is not yet
#: enqueued — see ``src.repositories.agent_triggers_pg._DISPATCHING_STATUS``,
#: which this mirrors so the route need not import the PG-only module just
#: for the string.
_DISPATCHING_STATUS = "dispatching"
#: Mirrors ``src.repositories.agent_triggers_pg._DISPATCH_LEASE_SECONDS`` —
#: used only for the cheap pre-render short-circuit below; the repository's
#: own check (inside the advisory lock) is the authoritative one and is what
#: actually takes a stale claim over.
_DISPATCH_LEASE_SECONDS = 60


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _not_found() -> HTTPException:
    return _err(404, "trigger_not_found", "Trigger not found")


def _dispatch_in_progress() -> HTTPException:
    return _err(
        503,
        "delivery_in_progress",
        "a dispatch for this delivery is already in progress; retry shortly",
    )


def _fire_url(request: Request, trigger_id: str) -> str:
    return f"{public_base_url(request=request)}/api/v1/triggers/{trigger_id}/fire"


def _serialize(row: dict[str, Any], request: Request) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "secret_enc"}
    for key in ("last_fired_at", "created_at", "updated_at"):
        if out.get(key) is not None:
            out[key] = out[key].isoformat() if isinstance(out[key], datetime) else str(out[key])
    out["fire_url"] = _fire_url(request, row["id"])
    return out


def _serialize_delivery(row: dict[str, Any]) -> dict[str, Any]:
    received = row.get("received_at")
    return {
        "delivery_id": row["delivery_id"],
        "received_at": received.isoformat() if isinstance(received, datetime) else received,
        "status": row["status"],
        "run_id": row.get("run_id"),
    }


def _load_agent_by_slug(slug: str, user: dict) -> dict[str, Any]:
    agent = agents_repo().get_by_slug(user["id"], slug)
    if agent is None or agent.get("deleted_at") is not None:
        raise _err(404, "agent_not_found", "Agent not found")
    return agent


def _load_trigger(agent: dict[str, Any], trigger_id: str) -> dict[str, Any]:
    row = agent_triggers_repo().get(trigger_id)
    if row is None or row["agent_id"] != agent["id"]:
        raise _not_found()
    return row


# -- validation --------------------------------------------------------------


def _validate_name(name: str) -> str:
    name = (name or "").strip()
    if not _NAME_RE.match(name):
        raise _err(
            422,
            "invalid_name",
            "name must be a single path-ish segment: letters, digits, '-' or '_' only, max 64 chars",
        )
    return name


def _validate_verifier(verifier: str) -> str:
    if verifier not in core.VERIFIERS:
        raise _err(422, "invalid_verifier", f"verifier must be one of: {', '.join(core.VERIFIERS)}")
    return verifier


def _validate_template(template: str) -> str:
    try:
        core.validate_template(template)
    except core.TemplateInvalid as exc:
        raise _err(422, "invalid_prompt_template", str(exc)) from None
    return template


def _validate_filter(values: Any) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise _err(422, "invalid_event_filter", "event_filter must be a list of event-type strings")
    try:
        return core.normalize_event_filter(values)
    except ValueError as exc:
        raise _err(422, "invalid_event_filter", str(exc)) from None


def _validate_payload_filter(values: Any) -> list[dict[str, Any]]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise _err(422, "invalid_payload_filter", "payload_filter must be a list of conditions")
    try:
        return core.normalize_payload_filter(values)
    except ValueError as exc:
        raise _err(422, "invalid_payload_filter", str(exc)) from None


def _validate_rate_limit(value: int | None) -> int:
    if value is None:
        return _DEFAULT_RATE_LIMIT_PER_HOUR
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_RATE_LIMIT_PER_HOUR:
        raise _err(422, "invalid_rate_limit", f"rate_limit_per_hour must be 1..{MAX_RATE_LIMIT_PER_HOUR}")
    return value


def _resolve_secret(verifier: str, supplied: str | None) -> str:
    """The secret to store: the provider-generated one when the verifier
    allows supplying it, otherwise a fresh 32-byte hex secret."""
    if supplied is None:
        return secrets.token_hex(32)
    if verifier not in core.SUPPLIABLE_SECRET_VERIFIERS:
        raise _err(
            422,
            "secret_not_allowed",
            f"a secret may be supplied only for the github and linear verifiers; {get_instance_brand_short()} generates the agnes secret",
        )
    value = supplied.strip()
    if not core.MIN_SECRET_LEN <= len(value) <= core.MAX_SECRET_LEN:
        raise _err(
            422,
            "invalid_secret",
            f"secret must be {core.MIN_SECRET_LEN}..{core.MAX_SECRET_LEN} characters",
        )
    return value


def _encrypt(secret_value: str) -> bytes:
    from app.secrets_vault import VaultKeyNotConfiguredError, can_store_secrets, encrypt_secret

    if not can_store_secrets():
        raise _err(409, "vault_key_not_configured", "set AGNES_VAULT_KEY on the server before storing secrets")
    try:
        return encrypt_secret(secret_value)
    except VaultKeyNotConfiguredError as exc:
        raise _err(409, "vault_key_not_configured", "set AGNES_VAULT_KEY on the server before storing secrets") from exc
    except RuntimeError as exc:
        raise _err(409, "vault_key_invalid", "AGNES_VAULT_KEY is set but is not a valid Fernet key") from exc


# -- request bodies ------------------------------------------------------------


class CreateTriggerRequest(BaseModel):
    name: str
    verifier: str
    prompt_template: str
    event_filter: list[Any] | None = None
    payload_filter: list[Any] | None = None
    rate_limit_per_hour: int | None = None
    enabled: bool = True
    #: github/linear only — the provider-generated signing secret.
    secret: str | None = None


class UpdateTriggerRequest(BaseModel):
    name: str | None = None
    prompt_template: str | None = None
    event_filter: list[Any] | None = None
    payload_filter: list[Any] | None = None
    rate_limit_per_hour: int | None = None
    enabled: bool | None = None


class RotateSecretRequest(BaseModel):
    #: github/linear only — the provider's newly generated secret.
    secret: str | None = None


# -- response bodies -----------------------------------------------------------


class TriggerOut(BaseModel):
    """One trigger's public shape — never ``secret_enc``."""

    id: str
    agent_id: str
    name: str
    verifier: str
    event_filter: list[str]
    payload_filter: list[dict[str, Any]]
    prompt_template: str
    enabled: bool
    rate_limit_per_hour: int
    last_fired_at: str | None = None
    last_status: str | None = None
    created_at: str
    updated_at: str
    created_by: str
    fire_url: str


class TriggerWithSecretOut(TriggerOut):
    """``TriggerOut`` plus the plaintext secret — shown exactly once, right
    after ``create`` or ``rotate-secret``. Never returned by a subsequent
    read (``GET``/``PATCH`` use the bare :class:`TriggerOut`)."""

    secret: str


class TriggerListResponse(BaseModel):
    data: list[TriggerOut]
    has_more: bool
    next_cursor: str | None = None


class TriggerDeliveryOut(BaseModel):
    delivery_id: str
    received_at: str | None = None
    status: str
    run_id: str | None = None


class TriggerDeliveryListResponse(BaseModel):
    data: list[TriggerDeliveryOut]
    has_more: bool
    next_cursor: str | None = None


class TriggerFireResponse(BaseModel):
    status: Literal["ignored", "duplicate", "accepted"]
    run_id: str | None = None


# ---------------------------------------------------------------------------
# Owner-scoped management
# ---------------------------------------------------------------------------


@router.get("/{slug}/triggers", response_model=TriggerListResponse)
async def list_triggers(
    slug: str,
    request: Request,
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
):
    deny_non_human(user, request, what="Inbound triggers are")
    agent = _load_agent_by_slug(slug, user)
    rows = agent_triggers_repo().list_for_agent(agent["id"])
    return {"data": [_serialize(r, request) for r in rows], "has_more": False, "next_cursor": None}


@router.post("/{slug}/triggers", status_code=201, response_model=TriggerWithSecretOut)
async def create_trigger(
    slug: str,
    payload: CreateTriggerRequest,
    request: Request,
    user: dict = Depends(require_session_token),
):
    deny_non_human(user, request, what="Inbound triggers are")
    agent = _load_agent_by_slug(slug, user)
    repo = agent_triggers_repo()
    if not _inbound_enabled():
        raise _err(403, "inbound_triggers_disabled", "inbound triggers are off on this instance")

    name = _validate_name(payload.name)
    verifier = _validate_verifier(payload.verifier)
    template = _validate_template(payload.prompt_template)
    event_filter = _validate_filter(payload.event_filter)
    payload_filter = _validate_payload_filter(payload.payload_filter)
    rate_limit = _validate_rate_limit(payload.rate_limit_per_hour)
    secret_value = _resolve_secret(verifier, payload.secret)

    if repo.get_by_name(agent["id"], name) is not None:
        raise _err(409, "trigger_name_taken", f"trigger name '{name}' is already in use for this agent")

    secret_enc = _encrypt(secret_value)
    trigger_id = uuid.uuid4().hex
    try:
        # Count-and-insert in ONE transaction under a per-agent advisory lock
        # (mirrors claim_accepted_within_limit's rate-limit pattern): a bare
        # `count_for_agent()` pre-check followed by a separate `create()`
        # left a window where two concurrent creates at 19 triggers could
        # both pass the count check and land as 21.
        created = repo.create_within_limit(
            id=trigger_id,
            agent_id=agent["id"],
            name=name,
            verifier=verifier,
            secret_enc=secret_enc,
            prompt_template=template,
            event_filter=event_filter,
            payload_filter=payload_filter,
            enabled=payload.enabled,
            rate_limit_per_hour=rate_limit,
            created_by=user["id"],
            limit=MAX_TRIGGERS_PER_AGENT,
        )
    except sa_exc.IntegrityError as exc:
        raise _err(409, "trigger_name_taken", f"trigger name '{name}' is already in use for this agent") from exc
    if not created:
        raise _err(400, "trigger_limit", f"agent already has the maximum of {MAX_TRIGGERS_PER_AGENT} triggers")

    row = repo.get(trigger_id)
    assert row is not None
    log_safe(
        user_id=user["id"],
        action="agent_trigger.create",
        resource=f"agent_trigger:{trigger_id}",
        params={
            "agent_id": agent["id"],
            "name": name,
            "verifier": verifier,
            "event_filter": event_filter,
            "payload_filter_count": len(payload_filter),
        },
        result="success",
    )
    out = _serialize(row, request)
    # Shown exactly once — never listed, never re-readable.
    out["secret"] = secret_value
    return out


@router.patch("/{slug}/triggers/{trigger_id}", response_model=TriggerOut)
async def update_trigger(
    slug: str,
    trigger_id: str,
    payload: UpdateTriggerRequest,
    request: Request,
    user: dict = Depends(require_session_token),
):
    deny_non_human(user, request, what="Inbound triggers are")
    agent = _load_agent_by_slug(slug, user)
    repo = agent_triggers_repo()
    current = _load_trigger(agent, trigger_id)

    updates = payload.model_dump(exclude_unset=True)
    for key in ("enabled", "name", "prompt_template"):
        if key in updates and updates[key] is None:
            raise _err(422, f"invalid_{key}", f"{key} may not be null")
    if updates.get("enabled") and not current["enabled"] and not bytes(current.get("secret_enc") or b""):
        raise _err(
            409,
            "trigger_secret_missing",
            "this trigger has no signing secret; rotate its secret before turning it on",
        )
    if "name" in updates:
        updates["name"] = _validate_name(updates["name"])
        existing = repo.get_by_name(agent["id"], updates["name"])
        if existing is not None and existing["id"] != trigger_id:
            raise _err(409, "trigger_name_taken", f"trigger name '{updates['name']}' is already in use")
    if "prompt_template" in updates:
        updates["prompt_template"] = _validate_template(updates["prompt_template"])
    if "event_filter" in updates:
        updates["event_filter"] = _validate_filter(updates["event_filter"])
    if "payload_filter" in updates:
        updates["payload_filter"] = _validate_payload_filter(updates["payload_filter"])
    if "rate_limit_per_hour" in updates:
        if updates["rate_limit_per_hour"] is None:
            raise _err(422, "invalid_rate_limit", "rate_limit_per_hour may not be null")
        updates["rate_limit_per_hour"] = _validate_rate_limit(updates["rate_limit_per_hour"])

    if updates:
        try:
            repo.update(trigger_id, **updates)
        except sa_exc.IntegrityError as exc:
            raise _err(409, "trigger_name_taken", "trigger name is already in use for this agent") from exc
        log_safe(
            user_id=user["id"],
            action="agent_trigger.update",
            resource=f"agent_trigger:{trigger_id}",
            params={"agent_id": agent["id"], "fields": sorted(updates)},
            result="success",
        )
    row = repo.get(trigger_id)
    assert row is not None
    return _serialize(row, request)


@router.delete("/{slug}/triggers/{trigger_id}", status_code=204)
async def delete_trigger(
    slug: str,
    request: Request,
    trigger_id: str,
    user: dict = Depends(require_session_token),
):
    deny_non_human(user, request, what="Inbound triggers are")
    agent = _load_agent_by_slug(slug, user)
    _load_trigger(agent, trigger_id)
    agent_triggers_repo().delete(trigger_id)
    log_safe(
        user_id=user["id"],
        action="agent_trigger.delete",
        resource=f"agent_trigger:{trigger_id}",
        params={"agent_id": agent["id"]},
        result="success",
    )


@router.post("/{slug}/triggers/{trigger_id}/rotate-secret", response_model=TriggerWithSecretOut)
async def rotate_trigger_secret(
    slug: str,
    trigger_id: str,
    request: Request,
    payload: RotateSecretRequest | None = None,
    user: dict = Depends(require_session_token),
):
    deny_non_human(user, request, what="Inbound triggers are")
    agent = _load_agent_by_slug(slug, user)
    row = _load_trigger(agent, trigger_id)
    secret_value = _resolve_secret(row["verifier"], payload.secret if payload else None)
    agent_triggers_repo().set_secret(trigger_id, _encrypt(secret_value))
    log_safe(
        user_id=user["id"],
        action="agent_trigger.rotate_secret",
        resource=f"agent_trigger:{trigger_id}",
        params={"agent_id": agent["id"], "supplied": bool(payload and payload.secret)},
        result="success",
    )
    fresh = agent_triggers_repo().get(trigger_id)
    assert fresh is not None
    out = _serialize(fresh, request)
    out["secret"] = secret_value
    return out


@router.get("/{slug}/triggers/{trigger_id}/deliveries", response_model=TriggerDeliveryListResponse)
async def list_trigger_deliveries(
    slug: str,
    request: Request,
    trigger_id: str,
    limit: int = Query(50, ge=1, le=_MAX_DELIVERIES_PAGE),
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
):
    deny_non_human(user, request, what="Inbound triggers are")
    agent = _load_agent_by_slug(slug, user)
    _load_trigger(agent, trigger_id)
    rows = agent_triggers_repo().list_deliveries(trigger_id, limit=limit)
    return {"data": [_serialize_delivery(r) for r in rows], "has_more": False, "next_cursor": None}


# ---------------------------------------------------------------------------
# Public fire route
# ---------------------------------------------------------------------------


def _inbound_enabled() -> bool:
    from app.instance_config import get_agent_inbound_triggers_enabled, get_agent_profiles_enabled

    return get_agent_profiles_enabled() and get_agent_inbound_triggers_enabled()


async def _read_bounded_body(request: Request) -> bytes:
    """Stream the body, aborting with ``413`` the moment it passes
    :data:`src.agent_triggers.MAX_BODY_BYTES` — never buffers an oversized
    body first (same discipline as ``app/api/sharepoint_webhooks.py``)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > core.MAX_BODY_BYTES:
        raise _err(413, "payload_too_large", f"body exceeds {core.MAX_BODY_BYTES} bytes")
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > core.MAX_BODY_BYTES:
            raise _err(413, "payload_too_large", f"body exceeds {core.MAX_BODY_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _reject(request: Request, trigger: dict[str, Any], reason: str) -> None:
    # The route carries no user identity, so this row IS the audit trail.
    log_safe(
        user_id=None,
        action="agent_trigger.rejected",
        resource=f"agent_trigger:{trigger['id']}",
        params={"agent_id": trigger["agent_id"], "verifier": trigger["verifier"], "reason": reason},
        result="denied",
        client_ip=trusted_client_ip(request),
    )


def _refuse_deactivated_owner(request: Request, trigger: dict[str, Any], delivery_id: str, now: datetime) -> None:
    repo = agent_triggers_repo()
    repo.claim_delivery(trigger["id"], delivery_id, status="owner_deactivated", received_at=now)
    repo.record_fire(trigger["id"], "owner_deactivated", at=now)
    _reject(request, trigger, "agent_owner_deactivated")


def _prune_old_deliveries(now: datetime) -> None:
    try:
        agent_triggers_repo().prune_deliveries(now - timedelta(days=core.DELIVERY_RETENTION_DAYS))
    except Exception:
        logger.warning("agent_trigger: delivery prune failed (non-fatal)", exc_info=True)


def _run_id_for_delivery(trigger_id: str, delivery_id: str) -> str:
    """The one run id a delivery can ever be accepted under."""
    digest = hashlib.sha256(f"agent-trigger:{trigger_id}:{delivery_id}".encode()).hexdigest()
    return f"run_{digest[:16]}"


def _existing_run(run_id: str) -> dict[str, Any] | None:
    try:
        return agent_runs_repo().get(run_id)
    except Exception:
        logger.warning("agent_trigger: could not read run %s (treated as absent)", run_id, exc_info=True)
        return None


def _job_key(trigger_id: str, delivery_id: str) -> str:
    return f"agent-trigger:{trigger_id}:{delivery_id}"


def _open_run(agent: dict[str, Any], trigger_id: str, run_id: str, prompt: str, job_id: str, now: datetime) -> bool:
    """Record the ``agent_runs`` row for a dispatched delivery. Recording a
    run never stops it (the job is already queued), so a failure is
    reported, not raised: the caller answers ``503`` and the sender's retry
    repairs the row (:func:`_repair_missing_run`). Returns whether the row
    now exists."""
    try:
        agent_runs_repo().open_run(
            id=run_id,
            agent_id=agent["id"],
            owner_user_id=agent["owner_user_id"],
            trigger_kind="webhook",
            prompt=prompt,
            trigger_ref=trigger_id,
            job_id=job_id,
            started_at=now,
        )
    except Exception:
        logger.warning("agent_trigger %s: could not open an agent_runs row", trigger_id, exc_info=True)
        return False
    from app.chat.agent_run_close import reconcile_run_with_job

    reconcile_run_with_job(job_id)
    return True


def _persisted_job(trigger_id: str, delivery_id: str) -> dict[str, Any] | None:
    """The job an earlier attempt of this delivery already enqueued, in ANY
    status (a finished one included — the jobs table's own idempotency only
    dedupes queued/running jobs), or ``None``. Raises when the lookup fails:
    "unknown" must never be read as "none", or the work runs twice."""
    key = _job_key(trigger_id, delivery_id)
    jobs = [j for j in jobs_repo().list_by_idempotency_prefix(key) if j.get("idempotency_key") == key]
    return jobs[0] if jobs else None


def _bind_run_to_job(agent: dict[str, Any], trigger_id: str, run_id: str, job: dict[str, Any], now: datetime) -> bool:
    """Open the run row for an already-enqueued ``job`` unless it exists.
    Returns whether it exists afterwards (a concurrent writer that won the
    insert counts)."""
    if _existing_run(run_id) is not None:
        return True
    prompt = str((job.get("payload_json") or {}).get("prompt") or "")
    return _open_run(agent, trigger_id, run_id, prompt, job["id"], now) or _existing_run(run_id) is not None


def _repair_missing_run(agent: dict[str, Any], trigger_id: str, delivery_id: str, run_id: str, now: datetime) -> bool:
    """A retried delivery whose job was queued but whose run row never landed
    (the insert failed after enqueue): open the row now, bound to that job.
    Returns whether the run row exists afterwards."""
    if _existing_run(run_id) is not None:
        return True
    try:
        job = _persisted_job(trigger_id, delivery_id)
    except Exception:
        logger.warning("agent_trigger %s: could not look up the job for run %s", trigger_id, run_id, exc_info=True)
        return False
    if job is None:
        return False
    return _bind_run_to_job(agent, trigger_id, run_id, job, now)


def _accept_persisted_job(
    agent: dict[str, Any], trigger_id: str, delivery_id: str, job: dict[str, Any], now: datetime
) -> JSONResponse:
    """A delivery whose job an earlier (crashed) attempt already enqueued:
    acknowledge THAT job — bind its run, flip the delivery to ``accepted`` —
    never enqueue the work a second time."""
    run_id = _run_id_for_delivery(trigger_id, delivery_id)
    recorded = _bind_run_to_job(agent, trigger_id, run_id, job, now)
    agent_triggers_repo().set_delivery_status(trigger_id, delivery_id, "accepted")
    if not recorded:
        raise _err(503, "run_not_recorded", "the run was queued but could not be recorded; retry the delivery")
    return JSONResponse({"status": "accepted", "run_id": run_id}, status_code=202)


def _lookup_persisted_job_or_503(trigger_id: str, delivery_id: str) -> dict[str, Any] | None:
    try:
        return _persisted_job(trigger_id, delivery_id)
    except Exception as exc:
        logger.warning("agent_trigger %s: could not look up delivery %s's job", trigger_id, delivery_id, exc_info=True)
        raise _err(
            503, "delivery_in_progress", "the delivery's earlier attempt could not be checked; retry it"
        ) from exc


@public_router.post(
    "/{trigger_id}/fire",
    status_code=202,
    responses={202: {"model": TriggerFireResponse}},
)
async def fire_trigger(trigger_id: str, request: Request):
    """Receive one signed delivery. See the module docstring for the order
    of checks; the response is always a status, never the agent's answer."""
    if not _inbound_enabled():
        raise _not_found()
    repo = agent_triggers_repo()
    trigger = repo.get(trigger_id)
    if trigger is None or not trigger["enabled"]:
        raise _not_found()
    agent = agents_repo().get_by_id(trigger["agent_id"])
    if agent is None or agent.get("deleted_at") is not None:
        raise _not_found()

    body = await _read_bounded_body(request)

    from app.secrets_vault import decrypt_optional

    secret_value = decrypt_optional(
        trigger["secret_enc"],
        context=f"agent_triggers.secret_enc[{trigger_id}]",
        hint="Every delivery will be refused until the secret is rotated.",
    )
    if not secret_value:
        _reject(request, trigger, "secret_unreadable")
        raise _err(401, "bad_signature", "signature verification failed")

    try:
        delivery = core.verify_delivery(trigger["verifier"], secret_value, request.headers, body, now=time.time())
    except core.DeliveryRejected as exc:
        _reject(request, trigger, exc.reason)
        message = (
            "timestamp outside the accepted window"
            if exc.reason == "stale_timestamp"
            else ("signature verification failed")
        )
        raise _err(401, exc.reason, message) from exc
    except core.InvalidPayload as err:
        raise _err(400, "invalid_payload", "body must be a non-empty JSON object") from err

    now = datetime.now(UTC)
    _prune_old_deliveries(now)

    existing = repo.get_delivery(trigger_id, delivery.delivery_id)
    matches = core.event_matches(delivery.event, trigger["event_filter"]) and core.payload_matches(
        delivery.payload, trigger["payload_filter"]
    )
    if not matches and (existing is None or existing["status"] not in ("accepted", _DISPATCHING_STATUS)):
        repo.claim_delivery(trigger_id, delivery.delivery_id, status="ignored", received_at=now)
        return JSONResponse({"status": "ignored"}, status_code=202)

    if existing is not None and existing["status"] == _DISPATCHING_STATUS:
        claimed_at = existing.get("received_at")
        if claimed_at is not None and (now - claimed_at).total_seconds() < _DISPATCH_LEASE_SECONDS:
            # A DIFFERENT, still in-flight (within its lease) delivery of
            # this exact id holds the claim — never "duplicate": that status
            # promises a run exists, and this one's enqueue might still fail.
            raise _dispatch_in_progress()
        # The lease expired: whoever held this claim crashed before ever
        # flipping it. If it got as far as enqueueing, that job IS this
        # delivery's work: acknowledge it here, before the rate-limit
        # refusal below (recovering it consumes no new slot). Otherwise do
        # NOT decide here — `claim_accepted_within_limit` below re-checks
        # under the per-trigger advisory lock and is what takes the claim
        # over.
        orphan_job = _lookup_persisted_job_or_503(trigger_id, delivery.delivery_id)
        if orphan_job is not None:
            return _accept_persisted_job(agent, trigger_id, delivery.delivery_id, orphan_job, now)
        if not matches:
            return JSONResponse({"status": "ignored"}, status_code=202)
    if existing is not None and existing["status"] == "accepted":
        dup_run = existing.get("run_id")
        if dup_run and not _repair_missing_run(agent, trigger_id, delivery.delivery_id, dup_run, now):
            raise _err(503, "run_not_recorded", "the run was queued but could not be recorded; retry the delivery")
        return JSONResponse({"status": "duplicate", "run_id": dup_run}, status_code=202)

    window_start = now - timedelta(hours=1)

    def _rate_limited() -> HTTPException:
        repo.record_fire(trigger_id, "rate_limited", at=now)
        _reject(request, trigger, "rate_limited")
        return _err(
            429, "rate_limited", f"trigger accepts at most {trigger['rate_limit_per_hour']} deliveries per hour"
        )

    # Cheap early refusal (before rendering). NOT the authoritative check —
    # concurrent deliveries can all read the same count here; the claim below
    # re-counts under a per-trigger lock.
    if repo.count_accepted_since(trigger_id, window_start) >= trigger["rate_limit_per_hour"]:
        repo.claim_delivery(trigger_id, delivery.delivery_id, status="rate_limited", received_at=now)
        raise _rate_limited()

    try:
        prompt = core.render_prompt(
            trigger["prompt_template"],
            payload=delivery.payload,
            event=delivery.event,
            delivery_id=delivery.delivery_id,
            trigger_name=trigger["name"],
        )
    except core.PromptRenderError as exc:
        repo.claim_delivery(trigger_id, delivery.delivery_id, status="render_failed", received_at=now)
        repo.record_fire(trigger_id, "render_failed", at=now)
        raise _err(422, "prompt_render_failed", str(exc)) from exc

    owner = users_repo().get_by_id(agent["owner_user_id"])
    if owner is None:
        repo.claim_delivery(trigger_id, delivery.delivery_id, status="failed", received_at=now)
        repo.record_fire(trigger_id, "failed_enqueue", at=now)
        raise _not_found()
    if owner.get("active") is False:
        await run_in_threadpool(_refuse_deactivated_owner, request, trigger, delivery.delivery_id, now)
        raise _err(403, "agent_owner_deactivated", "The agent is paused: its owner's account is deactivated")

    # Deterministic per delivery, so a retry of a delivery whose first attempt
    # died after enqueue (the job persisted, the response did not) binds the
    # SAME run to the SAME job instead of publishing a second run id for it.
    run_id = _run_id_for_delivery(trigger_id, delivery.delivery_id)
    # The claim is both the dedupe decision (two concurrent redeliveries of
    # the same id: exactly one wins) and the authoritative rate-limit check:
    # count + claim in one transaction under a per-trigger advisory lock, so
    # concurrent distinct deliveries cannot overshoot the hourly cap.
    outcome = repo.claim_accepted_within_limit(
        trigger_id,
        delivery.delivery_id,
        run_id=run_id,
        limit=trigger["rate_limit_per_hour"],
        since=window_start,
        received_at=now,
    )
    if outcome == "duplicate":
        winner = repo.get_delivery(trigger_id, delivery.delivery_id) or {}
        return JSONResponse({"status": "duplicate", "run_id": winner.get("run_id")}, status_code=202)
    if outcome == "in_progress":
        raise _dispatch_in_progress()
    if outcome == "rate_limited":
        raise _rate_limited()
    # outcome == "dispatching": this call won the claim. The row is NOT
    # "accepted" yet — that flip happens only once the job is actually
    # enqueued, below — so a concurrent redelivery landing right now sees
    # "dispatching" (retryable) rather than a premature "duplicate" for a
    # run that might never exist.

    existing_run = _existing_run(run_id)
    if existing_run is not None and existing_run.get("job_id"):
        # An earlier attempt got as far as opening the run: the work is
        # already queued (or done). Re-accept it, never enqueue it twice.
        repo.set_delivery_status(trigger_id, delivery.delivery_id, "accepted")
        return JSONResponse({"status": "accepted", "run_id": run_id}, status_code=202)
    # A job an earlier attempt enqueued before crashing (no run row opened)
    # may have FINISHED already — `enqueue`'s idempotency only covers
    # queued/running jobs, so enqueueing again would run the work twice.
    persisted = _lookup_persisted_job_or_503(trigger_id, delivery.delivery_id)
    if persisted is not None:
        return _accept_persisted_job(agent, trigger_id, delivery.delivery_id, persisted, now)

    # Fence the enqueue against our own claim: `now` is the exact
    # `received_at` this attempt wrote when it won (or took over) the claim
    # above. If our lease then expired while we were stalled (a GC pause, a
    # starved replica) and a later attempt took the claim over, that
    # takeover has since overwritten `received_at` with ITS OWN timestamp —
    # so this guard, evaluated in the SAME statement as the job INSERT,
    # fails and the insert never happens. Without it, `enqueue`'s own
    # idempotency guard (queued/running only) would not stop us from
    # duplicating work the new holder already ran to completion.
    #
    # `lock_key` closes a narrower window the guard alone cannot: it holds
    # the SAME per-trigger advisory lock a takeover
    # (`claim_accepted_within_limit`) takes, so a takeover cannot be
    # concurrently mid-transaction (its update to `received_at` uncommitted)
    # while our guard's snapshot is taken — it is either fully committed
    # (and our guard correctly sees it) or blocked until we release the
    # lock at commit.
    guard_sql, guard_params, guard_lock_key = repo.claim_guard_sql(trigger_id, delivery.delivery_id, claimed_at=now)
    trigger_payload = {
        "mode": "fresh",
        "owner_user_id": agent["owner_user_id"],
        "owner_email": owner["email"],
        "agent_id": agent["id"],
        "prompt": prompt,
        "metadata": {
            "trigger": "agent_trigger",
            "trigger_id": trigger_id,
            "delivery_id": delivery.delivery_id,
            "event": delivery.event,
        },
        "response_format": None,
        "origin": "webhook",
    }
    run_spec = {
        "id": run_id,
        "agent_id": agent["id"],
        "owner_user_id": agent["owner_user_id"],
        "trigger_kind": "webhook",
        "prompt": prompt,
        "trigger_ref": trigger_id,
        "started_at": now,
    }
    try:
        if agent_jobs.durable_runs_enabled():
            job = agent_jobs.create_job(
                trigger_payload,
                run=run_spec,
                idempotency_key=_job_key(trigger_id, delivery.delivery_id),
                require_sql=guard_sql,
                require_params=guard_params,
                lock_key=guard_lock_key,
            )
        elif use_pg():
            job = agent_jobs.create_legacy_job(
                trigger_payload,
                run=run_spec,
                idempotency_key=_job_key(trigger_id, delivery.delivery_id),
                require_sql=guard_sql,
                require_params=guard_params,
                lock_key=guard_lock_key,
            )
        else:
            job = jobs_repo().enqueue(
                _JOB_KIND,
                trigger_payload,
                idempotency_key=_job_key(trigger_id, delivery.delivery_id),
                max_attempts=job_max_attempts(_JOB_KIND, {"mode": "fresh"}),
                require_sql=guard_sql,
                require_params=guard_params,
                lock_key=guard_lock_key,
            )
    except Exception as err:
        logger.exception("agent_trigger %s: enqueue failed", trigger_id)
        repo.set_delivery_status(trigger_id, delivery.delivery_id, "failed")
        repo.record_fire(trigger_id, "failed_enqueue", at=now)
        raise _err(503, "enqueue_failed", "the run could not be queued; retry the delivery") from err

    if job is None:
        # The guard failed: a later attempt took our claim over (and may
        # already have enqueued and finished the job) while we were stalled.
        # Look at what the new holder produced instead of racing them; never
        # a 500, and no orphan run row (we never call `_open_run` here).
        existing_run = _existing_run(run_id)
        if existing_run is not None and existing_run.get("job_id"):
            repo.set_delivery_status(trigger_id, delivery.delivery_id, "accepted")
            return JSONResponse({"status": "accepted", "run_id": run_id}, status_code=202)
        persisted = _lookup_persisted_job_or_503(trigger_id, delivery.delivery_id)
        if persisted is not None:
            return _accept_persisted_job(agent, trigger_id, delivery.delivery_id, persisted, now)
        # The new holder hasn't enqueued yet either; ask the sender to retry
        # rather than racing them for the claim.
        raise _dispatch_in_progress()

    # The job exists now — a concurrent or later redelivery can find it via
    # `_repair_missing_run` even if the run-row write just below fails, so
    # this flip is safe the moment the enqueue itself has succeeded; it must
    # not wait on `_open_run`.
    repo.set_delivery_status(trigger_id, delivery.delivery_id, "accepted")
    recorded = job.get("run_id") == run_id or _open_run(agent, trigger_id, run_id, prompt, job["id"], now)
    repo.record_fire(trigger_id, "accepted", at=now)
    log_safe(
        user_id=None,
        action="agent_trigger.fire",
        resource=f"agent_trigger:{trigger_id}",
        params={
            "agent_id": agent["id"],
            "owner_user_id": agent["owner_user_id"],
            "verifier": trigger["verifier"],
            "event": delivery.event,
            "delivery_id": delivery.delivery_id,
            "run_id": run_id,
            "job_id": job["id"],
        },
        result="success",
        client_ip=trusted_client_ip(request),
    )
    if not recorded:
        # The job is queued and will run; only its run row is missing. A 503
        # makes the sender retry, and the retry's duplicate path opens the row
        # bound to this same job (`_repair_missing_run`) — never a second job.
        raise _err(503, "run_not_recorded", "the run was queued but could not be recorded; retry the delivery")
    return JSONResponse({"status": "accepted", "run_id": run_id}, status_code=202)
