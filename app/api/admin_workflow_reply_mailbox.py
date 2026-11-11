from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo
from src.workflows import reply_mailbox

router = APIRouter(prefix="/api/admin/workflows/reply-mailbox", tags=["workflows"])


def _require_enabled() -> None:
    from app.switches import switch_value
    from src.workflows import exposure

    if not (exposure.visible() and switch_value("workflow_email_send")):
        raise HTTPException(status_code=404, detail={"error": "feature_disabled"})


class ReplyMailboxBody(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=993, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1000)
    folder: str = Field(default="INBOX", max_length=100)


class ReplyMailboxStatus(BaseModel):
    has_value: bool


@router.get("", response_model=ReplyMailboxStatus)
def get_reply_mailbox(user: dict = Depends(require_admin), _on: None = Depends(_require_enabled)) -> dict:
    """Presence only: whether the reply mailbox credentials are set. Never a value."""
    has_value = system_secrets_repo().has(reply_mailbox.SECRET_NAME)
    log_safe(user_id=user.get("id"), action="workflow.reply_mailbox.read", resource=reply_mailbox.SECRET_NAME)
    return {"has_value": has_value}


@router.put("", status_code=204)
def set_reply_mailbox(
    body: ReplyMailboxBody, user: dict = Depends(require_super_admin), _on: None = Depends(_require_enabled)
) -> None:
    """Store or rotate the IMAP credentials of the mailbox that receives replies to workflow emails. Write-only: the password is never returned or audited."""
    value = json.dumps(body.model_dump())
    if reply_mailbox.parse_secret(value) is None:
        raise HTTPException(status_code=422, detail="invalid reply mailbox settings")
    try:
        system_secrets_repo().upsert(reply_mailbox.SECRET_NAME, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="workflow.reply_mailbox.set", resource=reply_mailbox.SECRET_NAME)


@router.delete("", status_code=204)
def delete_reply_mailbox(user: dict = Depends(require_super_admin), _on: None = Depends(_require_enabled)) -> None:
    """Remove the reply mailbox credentials."""
    system_secrets_repo().delete(reply_mailbox.SECRET_NAME)
    log_safe(user_id=user["id"], action="workflow.reply_mailbox.clear", resource=reply_mailbox.SECRET_NAME)
