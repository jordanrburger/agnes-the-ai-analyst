from __future__ import annotations

import hashlib
import logging
import math
import re
import secrets
import time
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.workflows import require_workflows_surface
from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_artifact_level
from app.auth.client_ip import trusted_client_ip
from app.auth.dependencies import get_current_user, require_session_token
from app.auth.public_url import public_base_url
from src import agent_triggers as core
from src.audit_helpers import log_safe
from src.repositories.workflow_triggers_pg import (
    ACCEPTED,
    DEFAULT_MAX_CONCURRENT_RUNS,
    DEFAULT_RATE_LIMIT_PER_HOUR,
    DUPLICATE,
    IGNORED,
    MAX_CONCURRENT_RUNS,
    MAX_RATE_LIMIT_PER_HOUR,
    RATE_LIMITED,
    REJECTED,
    NotTriggerOwner,
    TriggerNotDeclared,
)
from src.workflows import jira_events

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 256 * 1024
MAX_JSON_DEPTH = 20
MAX_JSON_NODES = 10_000
_EMBEDDED_ID_KEYS = ("delivery_id", "event_id", "deliveryId", "eventId")
_SUPPLIED_SECRET_PROVIDERS = frozenset(core.SUPPLIABLE_SECRET_VERIFIERS) | {"jira"}


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts), Depends(require_workflows_surface)])
public_router = APIRouter(prefix="/api/v1/workflow-triggers", tags=["workflows"])

_require_manage = require_artifact_level("manage")


class WebhookTriggerPut(BaseModel):
    provider: Literal["agnes", "github", "linear", "jira"] = Field(
        default="agnes",
        description="How deliveries are signed: agnes, github or linear for `webhook: true`, jira for an event trigger.",
    )
    secret: str | None = Field(
        default=None,
        max_length=core.MAX_SECRET_LEN,
        description="The signing secret the sender already uses. Only for github, linear and jira; Agnes makes one otherwise.",
    )
    rate_limit_per_hour: int = Field(default=DEFAULT_RATE_LIMIT_PER_HOUR, ge=1, le=MAX_RATE_LIMIT_PER_HOUR)
    max_concurrent_runs: int = Field(default=DEFAULT_MAX_CONCURRENT_RUNS, ge=1, le=MAX_CONCURRENT_RUNS)


class WebhookFireOut(BaseModel):
    status: Literal["accepted", "duplicate", "ignored"] = Field(
        description="accepted started a run, duplicate repeats an earlier call, ignored was dropped."
    )
    run_id: str | None = Field(
        default=None, description="The run the call started, or the earlier run for a duplicate."
    )


class WebhookTriggerRotate(BaseModel):
    secret: str | None = Field(default=None, max_length=core.MAX_SECRET_LEN)


class DeclaredJiraEvent(BaseModel):
    site: str
    project: str


class WebhookTriggerOut(BaseModel):
    armed: bool = Field(description="False when this workflow has no webhook trigger; the other fields are empty.")
    declared: bool = Field(
        default=False,
        description="True when the latest version declares `trigger: {webhook: true}` or an event trigger.",
    )
    declared_event: DeclaredJiraEvent | None = Field(
        default=None,
        description="The Jira site and project the active version starts on; the latest version's when nothing is active.",
    )
    pending_event: DeclaredJiraEvent | None = Field(
        default=None,
        description="The Jira site and project the latest saved version starts on, when that differs from the active version's.",
    )
    latest_start: Literal["webhook", "jira"] | None = Field(
        default=None, description="The kind of start the latest saved version declares."
    )
    active_start: Literal["webhook", "jira"] | None = Field(
        default=None, description="The kind of start the active version declares."
    )
    fire_url: str | None = None
    provider: str | None = None
    rate_limit_per_hour: int | None = None
    max_concurrent_runs: int | None = None
    armed_at: datetime | None = None
    accepted_24h: int = 0
    ignored_24h: int = 0
    rate_limited_24h: int = 0
    rejected_24h: int = Field(
        default=0,
        description=(
            "Signed calls turned away because too many runs were open, or because the call used an old address "
            "(the start was turned on again or its secret replaced since). Calls with a wrong signature or an old "
            "timestamp are not counted here; the audit log records them as workflow_trigger.rejected."
        ),
    )
    last_delivery_at: datetime | None = None


class WebhookTriggerSecretOut(WebhookTriggerOut):
    secret: str | None = Field(
        default=None, description="The signing secret, shown this once; empty when you supplied it yourself."
    )


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


def _not_owner() -> HTTPException:
    return _error(403, "not_owner", "only the workflow's owner manages its webhook trigger")


def _encrypt(value: str) -> bytes:
    from app.secrets_vault import VaultKeyState, encrypt_secret, vault_key_state

    state = vault_key_state()
    if state is VaultKeyState.ABSENT:
        raise _error(409, "vault_key_not_configured", "set AGNES_VAULT_KEY on the server before storing secrets")
    if state is VaultKeyState.INVALID:
        raise _error(409, "vault_key_invalid", "AGNES_VAULT_KEY is set but is not a valid Fernet key")
    return encrypt_secret(value)


def _owned(user: Any, request: Request, pub: dict, *, write: bool = True) -> None:
    from app.auth.human_witnessed import deny_non_human
    from src.repositories import workflows_repo

    pub_access.require_person(user)
    if write:
        deny_non_human(user, request, what="A webhook trigger is")
    workflow = workflows_repo().get(pub["id"])
    if workflow is None:
        raise _error(404, "not_a_workflow", "this artifact is not a workflow")
    if workflow["owner_user_id"] != human_id(user):
        raise _not_owner()


def _secret_for(provider: str, supplied: str | None) -> tuple[str, bool]:
    if supplied is None:
        return secrets.token_hex(32), True
    if provider not in _SUPPLIED_SECRET_PROVIDERS:
        raise _error(
            422, "secret_not_allowed", "a secret may be supplied only for the github, linear and jira providers"
        )
    value = supplied.strip()
    if not core.MIN_SECRET_LEN <= len(value) <= core.MAX_SECRET_LEN:
        raise _error(
            422, "invalid_secret", f"the secret must be {core.MIN_SECRET_LEN} to {core.MAX_SECRET_LEN} characters"
        )
    return value, False


def _event_view(definition: Any) -> dict[str, str] | None:
    event = jira_events.declared_event(definition)
    return {"site": event["site"], "project": event["project"]} if event is not None else None


def _start_kind(definition: Any, event: dict[str, str] | None) -> str | None:
    from src.repositories.workflow_triggers_pg import declares_webhook

    if event is not None:
        return "jira"
    return "webhook" if declares_webhook(definition) else None


def _declaration(artifact_id: str) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo, workflows_repo

    latest = (workflows_repo().latest_version(artifact_id) or {}).get("definition")
    latest_event = _event_view(latest)
    latest_start = _start_kind(latest, latest_event)
    out: dict[str, Any] = {
        "declared": latest_start is not None,
        "declared_event": latest_event,
        "pending_event": None,
        "latest_start": latest_start,
        "active_start": None,
    }
    active = workflow_activations_repo().get_active(artifact_id)
    if active is None:
        return out
    version = workflows_repo().get_version(artifact_id, active["version_number"])
    definition = (version or {}).get("definition")
    active_event = _event_view(definition)
    out["declared_event"] = active_event
    out["active_start"] = _start_kind(definition, active_event)
    out["pending_event"] = latest_event if latest_event is not None and latest_event != active_event else None
    return out


def _view(artifact_id: str, request: Request) -> dict[str, Any]:
    from src.repositories import workflow_triggers_repo

    repo = workflow_triggers_repo()
    row = repo.get(artifact_id)
    declaration = _declaration(artifact_id)
    if row is None:
        return {"armed": False, **declaration}
    return {
        "armed": True,
        **declaration,
        "fire_url": f"{public_base_url(request=request)}/api/v1/workflow-triggers/{artifact_id}/fire",
        "provider": row["provider"],
        "rate_limit_per_hour": row["rate_limit_per_hour"],
        "max_concurrent_runs": row["max_concurrent_runs"],
        "armed_at": row["armed_at"],
        **repo.health(artifact_id),
    }


@router.get("/api/workflows/{artifact_id}/webhook-trigger", response_model=WebhookTriggerOut)
def show_webhook_trigger(artifact_id: str, request: Request, ctx: Any = Depends(_require_manage)) -> dict:
    """Whether this workflow can be started by a signed webhook, where to send it and how deliveries went. The owner only; the secret is never shown again."""
    user, pub, _level = ctx
    _owned(user, request, pub, write=False)
    return _view(artifact_id, request)


@router.put("/api/workflows/{artifact_id}/webhook-trigger", response_model=WebhookTriggerSecretOut)
def arm_webhook_trigger(
    artifact_id: str,
    body: WebhookTriggerPut,
    request: Request,
    ctx: Any = Depends(_require_manage),
    _session: dict = Depends(require_session_token),
) -> dict:
    """Arm the webhook trigger and get its signing secret, shown once. Arming again replaces the secret. The owner only, from a signed-in session."""
    from src.repositories import workflow_triggers_repo

    user, pub, _level = ctx
    _owned(user, request, pub)
    secret, generated = _secret_for(body.provider, body.secret)
    encrypted = _encrypt(secret)
    try:
        workflow_triggers_repo().arm(
            artifact_id, encrypted, body.provider, body.rate_limit_per_hour, body.max_concurrent_runs, human_id(user)
        )
    except NotTriggerOwner as exc:
        raise _not_owner() from exc
    except TriggerNotDeclared as exc:
        raise _error(409, "trigger_not_declared", exc.message) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.webhook_trigger.arm",
        resource=artifact_id,
        params={
            "provider": body.provider,
            "rate_limit_per_hour": body.rate_limit_per_hour,
            "max_concurrent_runs": body.max_concurrent_runs,
        },
    )
    return {**_view(artifact_id, request), "secret": secret if generated else None}


@router.delete("/api/workflows/{artifact_id}/webhook-trigger", status_code=204)
def disarm_webhook_trigger(
    artifact_id: str,
    request: Request,
    ctx: Any = Depends(_require_manage),
    _session: dict = Depends(require_session_token),
) -> None:
    """Stop accepting webhook deliveries. Runs already started continue. The owner only, from a signed-in session."""
    from src.repositories import workflow_triggers_repo

    user, pub, _level = ctx
    _owned(user, request, pub)
    try:
        removed = workflow_triggers_repo().disarm(artifact_id, human_id(user))
    except NotTriggerOwner as exc:
        raise _not_owner() from exc
    if not removed:
        raise _error(404, "webhook_trigger_not_found", "this workflow has no webhook trigger")
    log_safe(user_id=human_id(user), action="workflow.webhook_trigger.disarm", resource=artifact_id, params={})


@router.post("/api/workflows/{artifact_id}/webhook-trigger/rotate-secret", response_model=WebhookTriggerSecretOut)
def rotate_webhook_trigger_secret(
    artifact_id: str,
    request: Request,
    body: WebhookTriggerRotate | None = None,
    ctx: Any = Depends(_require_manage),
    _session: dict = Depends(require_session_token),
) -> dict:
    """Replace the signing secret and show the new one once. The owner only, from a signed-in session."""
    from src.repositories import workflow_triggers_repo

    user, pub, _level = ctx
    _owned(user, request, pub)
    repo = workflow_triggers_repo()
    current = repo.get(artifact_id)
    if current is None:
        raise _error(404, "webhook_trigger_not_found", "this workflow has no webhook trigger")
    secret, generated = _secret_for(current["provider"], body.secret if body else None)
    try:
        rotated = repo.rotate_secret(artifact_id, _encrypt(secret), human_id(user))
    except NotTriggerOwner as exc:
        raise _not_owner() from exc
    if not rotated:
        raise _error(404, "webhook_trigger_not_found", "this workflow has no webhook trigger")
    log_safe(user_id=human_id(user), action="workflow.webhook_trigger.rotate", resource=artifact_id, params={})
    return {**_view(artifact_id, request), "secret": secret if generated else None}


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "trigger_not_found", "message": "Trigger not found"})


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


async def _read_bounded_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _refuse(413, "payload_too_large", f"body exceeds {MAX_BODY_BYTES} bytes")
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            raise _refuse(413, "payload_too_large", f"body exceeds {MAX_BODY_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def payload_problem(payload: Any) -> str | None:
    stack: list[tuple[Any, int]] = [(payload, 1)]
    nodes = 0
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if depth > MAX_JSON_DEPTH:
            return f"nesting deeper than {MAX_JSON_DEPTH} levels"
        if nodes > MAX_JSON_NODES:
            return f"more than {MAX_JSON_NODES} values"
        if isinstance(value, float) and not math.isfinite(value):
            return "a number that is not finite"
        if isinstance(value, str):
            if "\x00" in value:
                return "text with a null character"
            if not _encodable(value):
                return "text that is not valid Unicode"
        elif isinstance(value, dict):
            for key, item in value.items():
                if "\x00" in key:
                    return "a key with a null character"
                if not _encodable(key):
                    return "a key that is not valid Unicode"
                stack.append((item, depth + 1))
        elif isinstance(value, list):
            stack.extend((item, depth + 1) for item in value)
    return None


_PRINTABLE = re.compile(r"\A[\x21-\x7e]{1,128}\Z")


def dedupe_key(provider: str, headers: Any, body: bytes, payload: dict[str, Any]) -> str:
    if provider == "agnes":
        stamp = str(headers.get("x-agnes-timestamp", "")).strip()
        return "sha256:" + hashlib.sha256(stamp.encode("utf-8") + b"." + body).hexdigest()
    for name in _EMBEDDED_ID_KEYS:
        value = payload.get(name)
        if isinstance(value, str) and _PRINTABLE.match(value):
            return f"id:{value}"
    return "sha256:" + hashlib.sha256(body).hexdigest()


def _audit_reject(request: Request, artifact_id: str, provider: str, reason: str) -> None:
    log_safe(
        user_id=None,
        action="workflow_trigger.rejected",
        resource=f"workflow:{artifact_id}",
        params={"provider": provider, "reason": reason},
        result="denied",
        client_ip=trusted_client_ip(request),
    )


def _kick(run_id: str) -> None:
    from src.workflows.engine.jobs import kick_run

    try:
        kick_run(run_id)
    except Exception:
        logger.warning("workflow_trigger: could not start run %s; the sweep will pick it up", run_id, exc_info=True)


async def _admit_signed(
    request: Request, repo: Any, artifact_id: str, trigger: dict, secret_value: str, body: bytes
) -> dict[str, Any]:
    provider = trigger["provider"]
    try:
        delivery = core.verify_delivery(provider, secret_value, request.headers, body, now=time.time())
    except core.DeliveryRejected as exc:
        _audit_reject(request, artifact_id, provider, exc.reason)
        message = (
            "timestamp outside the accepted window"
            if exc.reason == "stale_timestamp"
            else "signature verification failed"
        )
        raise _refuse(401, exc.reason, message) from exc
    except (core.InvalidPayload, RecursionError) as err:
        raise _refuse(400, "invalid_payload", "body must be a non-empty JSON object") from err

    problem = payload_problem(delivery.payload)
    if problem is not None:
        raise _refuse(400, "invalid_payload", f"the body has {problem}")

    key = dedupe_key(provider, request.headers, body, delivery.payload)
    try:
        result = await run_in_threadpool(
            lambda: repo.admit(
                artifact_id,
                dedupe_key=key,
                size_bytes=len(body),
                payload=delivery.payload,
                generation=trigger["generation"],
                provider=provider,
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("workflow_trigger: admission failed for workflow %s (%s)", artifact_id, type(exc).__name__)
        raise _refuse(500, "admission_failed", "the delivery could not be recorded; retry it") from None
    return result


async def _admit_jira(
    request: Request, repo: Any, artifact_id: str, trigger: dict, secret_value: str, body: bytes
) -> dict[str, Any]:
    try:
        jira_events.verify_signature(secret_value, request.headers, body)
    except jira_events.BadSignature as err:
        _audit_reject(request, artifact_id, "jira", "bad_signature")
        raise _refuse(401, "bad_signature", "signature verification failed") from err
    try:
        payload = jira_events.parse_body(body)
    except jira_events.InvalidEvent as err:
        raise _refuse(400, "invalid_payload", "body must be a non-empty JSON object") from err
    try:
        jira_events.check_timestamp(payload, now=time.time())
    except jira_events.StaleTimestamp as err:
        _audit_reject(request, artifact_id, "jira", "stale_timestamp")
        raise _refuse(401, "stale_timestamp", "timestamp outside the accepted window") from err
    problem = jira_events.value_problem(payload)
    if problem is not None:
        raise _refuse(400, "invalid_payload", f"the body has {problem}")
    try:
        event = jira_events.facts(payload)
        event_input = jira_events.projection(payload, event) if event.event == jira_events.ISSUE_CREATED_EVENT else {}
    except jira_events.InvalidEvent as exc:
        raise _refuse(400, "invalid_payload", str(exc)) from exc
    try:
        return await run_in_threadpool(
            lambda: repo.admit_jira(
                artifact_id,
                facts=event,
                event_input=event_input,
                size_bytes=len(body),
                generation=trigger["generation"],
            )
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("workflow_trigger: admission failed for workflow %s (%s)", artifact_id, type(exc).__name__)
        raise _refuse(500, "admission_failed", "the delivery could not be recorded; retry it") from None


@public_router.post("/{artifact_id}/fire", status_code=202, response_model=WebhookFireOut)
async def fire_workflow_trigger(artifact_id: str, request: Request):
    """Receive one signed delivery and start a live run of the workflow. The answer is a status and a run id, never the run's output."""
    from app.instance_config import get_agent_workflows_works

    if not get_agent_workflows_works():
        raise _not_found()
    from src.repositories import workflow_triggers_repo

    repo = await run_in_threadpool(workflow_triggers_repo)
    trigger = await run_in_threadpool(repo.get, artifact_id)
    if trigger is None or not trigger["enabled"]:
        raise _not_found()
    provider = trigger["provider"]

    body = await _read_bounded_body(request)

    from app.secrets_vault import decrypt_optional

    secret_value = decrypt_optional(
        trigger["secret_enc"],
        context=f"workflow_triggers.secret_enc[{artifact_id}]",
        hint="Every delivery will be refused until the secret is rotated.",
    )
    if not secret_value:
        _audit_reject(request, artifact_id, provider, "secret_unreadable")
        raise _refuse(401, "bad_signature", "signature verification failed")

    if provider == "jira":
        result = await _admit_jira(request, repo, artifact_id, trigger, secret_value, body)
    else:
        result = await _admit_signed(request, repo, artifact_id, trigger, secret_value, body)
    outcome = result["outcome"]
    if outcome == "unknown":
        raise _not_found()
    log_safe(
        user_id=None,
        action="workflow_trigger.fire",
        resource=f"workflow:{artifact_id}",
        params={"provider": provider, "outcome": outcome, "run_id": result.get("run_id"), "size_bytes": len(body)},
        result="success" if outcome in (ACCEPTED, IGNORED, DUPLICATE) else "denied",
        client_ip=trusted_client_ip(request),
    )
    if outcome == RATE_LIMITED:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "rate_limited",
                "message": f"this trigger accepts at most {result['limit']} deliveries per hour",
            },
            headers={"Retry-After": "60"},
        )
    if outcome == REJECTED:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "too_many_open_runs",
                "message": f"this trigger allows at most {result['limit']} runs open at once",
            },
            headers={"Retry-After": "60"},
        )
    if outcome == ACCEPTED:
        await run_in_threadpool(_kick, result["run_id"])
        return JSONResponse({"status": "accepted", "run_id": result["run_id"]}, status_code=202)
    if outcome == DUPLICATE:
        return JSONResponse({"status": "duplicate", "run_id": result["run_id"]}, status_code=202)
    return JSONResponse({"status": "ignored"}, status_code=202)


__all__ = ["public_router", "router"]
