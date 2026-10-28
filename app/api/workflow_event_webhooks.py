from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.workflows import require_workflows_enabled
from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_artifact_level
from app.auth.dependencies import get_current_user
from src.audit_helpers import log_safe
from src.repositories.workflow_event_webhooks_pg import NotWorkflowOwner

MAX_URL_CHARS = 2000


def require_artifacts(user: Any = Depends(get_current_user)) -> None:
    pub_access.ensure_artifacts_enabled()


router = APIRouter(tags=["workflows"], dependencies=[Depends(require_artifacts), Depends(require_workflows_enabled)])

_require_manage = require_artifact_level("manage")


class EventWebhookPut(BaseModel):
    url: str = Field(
        min_length=1,
        max_length=MAX_URL_CHARS,
        description="The HTTPS address that receives the events. It must resolve to a public address.",
    )


class EventWebhookOut(BaseModel):
    configured: bool = Field(description="False when this workflow has no event address; the other fields are empty.")
    url: str | None = None
    enabled: bool | None = Field(
        default=None, description="False after repeated failed deliveries until the owner re-enables it."
    )
    consecutive_failures: int = 0
    disabled_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_status: int | None = Field(default=None, description="The HTTP status of the last attempt, when it got one.")
    last_error: str | None = Field(default=None, description="url_refused, request_failed or http_<status>.")
    queued: int = 0
    delivered: int = 0
    dead: int = Field(default=0, description="Events given up on after eight failed attempts.")
    dropped: int = 0


class EventWebhookSecretOut(EventWebhookOut):
    secret: str = Field(description="The signing secret. Shown this once; save it now.")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


def _encrypt(value: str) -> bytes:
    from app.secrets_vault import VaultKeyNotConfiguredError, can_store_secrets, encrypt_secret

    if not can_store_secrets():
        raise _error(409, "vault_key_not_configured", "set AGNES_VAULT_KEY on the server before storing secrets")
    try:
        return encrypt_secret(value)
    except VaultKeyNotConfiguredError:
        raise _error(409, "vault_key_not_configured", "set AGNES_VAULT_KEY on the server before storing secrets")
    except RuntimeError:
        raise _error(409, "vault_key_invalid", "AGNES_VAULT_KEY is set but is not a valid Fernet key")


def _not_owner() -> HTTPException:
    return _error(403, "not_owner", "only the workflow's owner manages its event address")


def _owned(user: Any, pub: dict) -> None:
    from src.repositories import workflows_repo

    pub_access.require_person(user)
    workflow = workflows_repo().get(pub["id"])
    if workflow is None:
        raise _error(404, "not_a_workflow", "this artifact is not a workflow")
    if workflow["owner_user_id"] != human_id(user):
        raise _not_owner()


def _view(artifact_id: str) -> dict[str, Any]:
    from src.repositories import workflow_event_webhooks_repo

    repo = workflow_event_webhooks_repo()
    row = repo.get(artifact_id)
    if row is None:
        return {"configured": False}
    return {
        "configured": True,
        "url": row["url"],
        "enabled": row["enabled"],
        "consecutive_failures": row["consecutive_failures"],
        "disabled_at": row["disabled_at"],
        "last_attempt_at": row["last_attempt_at"],
        "last_success_at": row["last_success_at"],
        "last_status": row["last_status"],
        "last_error": row["last_error"],
        **repo.health(artifact_id),
    }


def _checked_url(raw: str) -> str:
    from app.chat.webhook_delivery import validate_and_resolve

    url = raw.strip()
    parsed = urlparse(url)
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise _error(400, "webhook_url_forbidden", "the address must not carry a login or a fragment")
    try:
        validate_and_resolve(url)
    except ValueError as exc:
        raise _error(400, "webhook_url_forbidden", str(exc)) from exc
    return url


@router.get("/api/workflows/{artifact_id}/event-webhook", response_model=EventWebhookOut)
def show_event_webhook(artifact_id: str, ctx: Any = Depends(_require_manage)) -> dict:
    """The address that receives this workflow's run events and how its deliveries are going. The owner only; the signing secret is never shown again."""
    user, pub, _level = ctx
    _owned(user, pub)
    return _view(artifact_id)


@router.put("/api/workflows/{artifact_id}/event-webhook", response_model=EventWebhookSecretOut)
def set_event_webhook(artifact_id: str, body: EventWebhookPut, ctx: Any = Depends(_require_manage)) -> dict:
    """Set the HTTPS address that receives run events (started, waiting, finished) and get a new signing secret, shown once. Events still queued for the old address are dropped. The owner only."""
    from src.repositories import workflow_event_webhooks_repo

    user, pub, _level = ctx
    _owned(user, pub)
    url = _checked_url(body.url)
    secret = secrets.token_hex(32)
    try:
        workflow_event_webhooks_repo().set_url(artifact_id, url, _encrypt(secret), human_id(user))
    except NotWorkflowOwner as exc:
        raise _not_owner() from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.event_webhook.set",
        resource=artifact_id,
        params={"host": urlparse(url).hostname},
    )
    return {**_view(artifact_id), "secret": secret}


@router.delete("/api/workflows/{artifact_id}/event-webhook", status_code=204)
def remove_event_webhook(artifact_id: str, ctx: Any = Depends(_require_manage)) -> None:
    """Stop sending run events. Events still queued are dropped. The owner only."""
    from src.repositories import workflow_event_webhooks_repo

    user, pub, _level = ctx
    _owned(user, pub)
    try:
        removed = workflow_event_webhooks_repo().remove(artifact_id, human_id(user))
    except NotWorkflowOwner as exc:
        raise _not_owner() from exc
    if not removed:
        raise _error(404, "event_webhook_not_found", "this workflow has no event address")
    log_safe(user_id=human_id(user), action="workflow.event_webhook.remove", resource=artifact_id, params={})


@router.post("/api/workflows/{artifact_id}/event-webhook/rotate-secret", response_model=EventWebhookSecretOut)
def rotate_event_webhook_secret(artifact_id: str, ctx: Any = Depends(_require_manage)) -> dict:
    """Replace the signing secret and show the new one once. The owner only."""
    from src.repositories import workflow_event_webhooks_repo

    user, pub, _level = ctx
    _owned(user, pub)
    secret = secrets.token_hex(32)
    encrypted = _encrypt(secret)
    try:
        rotated = workflow_event_webhooks_repo().rotate_secret(artifact_id, encrypted, human_id(user))
    except NotWorkflowOwner as exc:
        raise _not_owner() from exc
    if not rotated:
        raise _error(404, "event_webhook_not_found", "this workflow has no event address")
    log_safe(user_id=human_id(user), action="workflow.event_webhook.rotate", resource=artifact_id, params={})
    return {**_view(artifact_id), "secret": secret}


@router.post("/api/workflows/{artifact_id}/event-webhook/reenable", response_model=EventWebhookOut)
def reenable_event_webhook(artifact_id: str, ctx: Any = Depends(_require_manage)) -> dict:
    """Turn deliveries back on after they were stopped by repeated failures. The owner only."""
    from src.repositories import workflow_event_webhooks_repo

    user, pub, _level = ctx
    _owned(user, pub)
    try:
        enabled = workflow_event_webhooks_repo().reenable(artifact_id, human_id(user))
    except NotWorkflowOwner as exc:
        raise _not_owner() from exc
    if not enabled:
        raise _error(404, "event_webhook_not_found", "this workflow has no event address")
    log_safe(user_id=human_id(user), action="workflow.event_webhook.reenable", resource=artifact_id, params={})
    return _view(artifact_id)


__all__ = ["router"]
