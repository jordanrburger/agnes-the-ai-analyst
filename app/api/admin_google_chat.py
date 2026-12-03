from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.instance_config import with_brand
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.google_chat import secrets
from src.google_chat.client import forget_credentials
from src.google_chat.sender import send_dm

router = APIRouter(prefix="/api/admin/google-chat", tags=["admin-google-chat"])

TEST_MESSAGE = "{brand} Google Chat test message"

HINTS: dict[str, str] = {
    "sent": "The test message is in your Google Chat direct messages with the Agnes app.",
    "disabled": "Turn on the google_chat_notifications switch.",
    "not_configured": "Store the service account key first.",
    "opted_out": "You turned Google Chat messages off in your notification settings; turn them back on to test.",
    "inactive": "Your {brand} account is not active.",
    "not_in_directory": "Your {brand} email address is not a user in the Google Workspace directory.",
    "inactive_in_workspace": "Your Google Workspace user is suspended or archived.",
    "identity_mismatch": "The Workspace user for this email address changed or does not carry that address. "
    "If the change is expected, run the test again with rebind for yourself, or forget the person's Google Chat "
    "binding (agnes admin google-chat forget-binding) so the next message looks them up again.",
    "dm_not_found": "The Agnes Chat app has no direct message with you. Install the Chat app for the "
    "organization in the Google Admin console, then try again in a few minutes.",
    "directory_forbidden": "Assign the service account a Workspace admin role with Users > Read.",
    "chat_forbidden": "Google Chat refused the app. Check that the Chat API is configured with the Agnes app "
    "and that the app is installed for the organization.",
    "key_invalid": "Google refused the stored service account key, or it cannot be read. Store a new key.",
    "rate_limited": "Google is rate-limiting the app. Try again in a minute.",
    "unavailable": "Google could not be reached. Check outbound HTTPS to chat.googleapis.com, "
    "admin.googleapis.com and oauth2.googleapis.com.",
    "uncertain": "The request timed out after it was sent; the message may still arrive.",
    "rejected": "Google rejected the request.",
}


class GoogleChatKeyBody(BaseModel):
    value: str


class GoogleChatStatus(BaseModel):
    """Whether Google Chat notifications can send. Never the key itself."""

    enabled: bool
    has_key: bool
    usable: bool
    client_email: str | None = None
    key_id: str | None = None


class GoogleChatTestBody(BaseModel):
    rebind: bool = False


class GoogleChatTestResult(BaseModel):
    """The outcome of a test message to the calling admin: `status` is `sent`, `not_linked` or `failed`."""

    status: Literal["sent", "not_linked", "failed"]
    reason: str
    detail: str


def require_google_chat_enabled() -> None:
    if not secrets.enabled():
        raise HTTPException(status_code=404, detail={"kind": "google_chat_disabled"})


def _status() -> GoogleChatStatus:
    has_key, usable, client_email, key_id = secrets.key_status()
    return GoogleChatStatus(
        enabled=secrets.enabled(), has_key=has_key, usable=usable, client_email=client_email, key_id=key_id
    )


@router.get("", response_model=GoogleChatStatus)
def google_chat_status(_admin: dict = Depends(require_admin)) -> GoogleChatStatus:
    """Whether a service account key is stored and usable, and the service account's email. Never the key."""
    require_google_chat_enabled()
    return _status()


@router.put("/service-account-key", response_model=GoogleChatStatus)
def set_google_chat_key(body: GoogleChatKeyBody, user: dict = Depends(require_super_admin)) -> GoogleChatStatus:
    """Store or rotate the Google Chat app's service account key (the JSON key file). Write-only; the next message uses it."""
    require_google_chat_enabled()
    try:
        secrets.store_key(body.value)
    except secrets.InvalidServiceAccountKey as exc:
        raise HTTPException(
            status_code=422, detail={"kind": "invalid_service_account_key", "message": str(exc)}
        ) from exc
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    forget_credentials()
    log_safe(
        user_id=user["id"],
        action="google_chat.secret.set",
        resource="system_secret:google_chat/service_account_key",
        params={},
    )
    return _status()


@router.delete("/service-account-key", status_code=204)
def delete_google_chat_key(user: dict = Depends(require_super_admin)) -> None:
    """Clear the Google Chat service account key. Google Chat messages stop until a new key is stored."""
    require_google_chat_enabled()
    secrets.clear_key()
    forget_credentials()
    log_safe(
        user_id=user["id"],
        action="google_chat.secret.clear",
        resource="system_secret:google_chat/service_account_key",
        params={},
    )


@router.post("/test", response_model=GoogleChatTestResult)
def send_google_chat_test(
    body: GoogleChatTestBody | None = None, user: dict = Depends(require_admin)
) -> GoogleChatTestResult:
    """Send a test direct message to the calling admin in Google Chat and say what happened. `rebind` forgets your stored Google Chat binding first."""
    require_google_chat_enabled()
    rebind = bool(body and body.rebind)
    result = send_dm(str(user["id"]), with_brand(TEST_MESSAGE), rebind=rebind)
    log_safe(
        user_id=user["id"],
        action="google_chat.test",
        resource=f"user:{user['id']}",
        params={"status": result.status, "reason": result.reason, "rebind": rebind},
    )
    return GoogleChatTestResult(
        status=result.status,
        reason=result.reason,
        detail=with_brand(HINTS.get(result.reason, "")),
    )


@router.delete("/bindings/{user_id}", status_code=204)
def forget_google_chat_binding(user_id: str, admin: dict = Depends(require_admin)) -> None:
    """Forget one person's Google Chat binding, so the next message looks them up in the Workspace directory again. Use it after their Workspace user changed."""
    require_google_chat_enabled()
    from src.repositories import google_chat_bindings_repo, users_repo

    if users_repo().get_by_id(user_id) is None:
        raise HTTPException(status_code=404, detail={"kind": "user_not_found"})
    removed = google_chat_bindings_repo().delete(user_id)
    log_safe(
        user_id=admin["id"],
        action="google_chat.binding.clear",
        resource=f"user:{user_id}",
        params={"target_user_id": user_id, "removed": removed},
    )
