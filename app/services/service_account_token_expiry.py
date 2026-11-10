from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

JOB_KIND = "service-account-token-expiry"
KIND = "service_account_token_expiry"
TARGET = "personal_access_token"
REVOKED = "Token revoked"
EXPIRED = "Token expired"
DEACTIVATED = "Service account deactivated"


def event_key(token_id: str) -> str:
    return f"{KIND}:{token_id}"


def _aware(value: Any) -> datetime | None:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _moment(value: datetime) -> str:
    return f"{value.astimezone(UTC):%Y-%m-%d %H:%M} UTC"


def _account_label(token: dict) -> tuple[str, str]:
    slug = str(token.get("user_email") or "").split("@", 1)[0]
    name = token.get("user_name")
    return slug, (f"{name} ({slug})" if name and name != slug else slug)


def _notice(token: dict, expires_at: datetime) -> dict[str, Any]:
    from app.auth.token_scopes import scopes_of

    slug, account = _account_label(token)
    scopes = scopes_of(token)
    reach = (
        f"with the token scopes {', '.join(scopes)}" if scopes else "with no token scopes (the account's full reach)"
    )
    last_used_at = _aware(token.get("last_used_at"))
    if last_used_at is None:
        used = "It was never used."
    else:
        where = f" from {token['last_used_ip']}" if token.get("last_used_ip") else ""
        used = f"Last used {_moment(last_used_at)}{where}."
    return {
        "kind": KIND,
        "title": f"Service account token expires {expires_at.astimezone(UTC):%Y-%m-%d}: {slug} · {token['name']}",
        "body": (
            f"Token {token['name']!r} of the service account {account}, {reach}, expires {_moment(expires_at)}. "
            f"{used} Mint a replacement, move the automation to it, then revoke this token."
        ),
        "url": f"/admin/service-accounts/{token['user_id']}",
        "event_key": event_key(str(token["id"])),
        "target_type": TARGET,
        "target_id": str(token["id"]),
    }


def _closing_reason(row: dict | None, users: Any, now: datetime) -> str | None:
    if row is None or row.get("revoked_at") is not None:
        return REVOKED
    expires_at = _aware(row.get("expires_at"))
    if expires_at is not None and expires_at <= now:
        return EXPIRED
    account = users.get_by_id(str(row["user_id"]))
    if account is None or not account.get("active"):
        return DEACTIVATED
    return None


def _resolve_closed(inbox: Any, tokens: Any, users: Any, now: datetime) -> list[str]:
    resolved: list[str] = []
    for token_id in sorted({str(row["target_id"]) for row in inbox.open_target_rows(KIND, TARGET)}):
        reason = _closing_reason(tokens.get_by_id(token_id), users, now)
        if reason is not None:
            inbox.resolve(event_key(token_id), reason)
            resolved.append(token_id)
    return resolved


def _store_for_each(inbox: Any, recipient_ids: list[str], notice: dict[str, Any]) -> tuple[list[str], bool]:
    from app.notifications import inbox_envelope

    envelope = inbox_envelope(notice)
    if envelope is None:
        return [], False
    added: list[str] = []
    complete = True
    for user_id in recipient_ids:
        try:
            if inbox.add(user_id=user_id, **envelope) is not False:
                added.append(user_id)
        except Exception:
            complete = False
            logger.warning("service-account-token-expiry: inbox write failed for %s", user_id, exc_info=True)
    return added, complete


def run_service_account_token_expiry(payload: dict | None = None) -> dict[str, Any]:
    from app.notifications import admin_recipients, publish_notification
    from src.repositories import access_token_repo, notifications_inbox_repo, use_pg, users_repo
    from src.service_accounts import expiry_warning_days, service_accounts_v2_enabled

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    if not service_accounts_v2_enabled():
        return {"status": "skipped", "reason": "service_accounts_v2_disabled"}
    tokens = access_token_repo()
    inbox = notifications_inbox_repo()
    now = datetime.now(UTC)
    resolved = _resolve_closed(inbox, tokens, users_repo(), now)
    recipient_ids = [r["id"] for r in admin_recipients()]
    if not recipient_ids:
        logger.warning("service-account-token-expiry: no admin recipients found, no token was warned of")
        return {"status": "skipped", "reason": "no_admin_recipients", "resolved": resolved}

    warned: list[str] = []
    for token in tokens.list_service_account_tokens_to_warn(now, now + timedelta(days=expiry_warning_days())):
        expires_at = _aware(token.get("expires_at"))
        if expires_at is None:
            continue
        notice = _notice(token, expires_at)
        added, complete = _store_for_each(inbox, recipient_ids, notice)
        for user_id in added:
            publish_notification(user_id, notice, inbox=False)
        if not complete:
            continue
        tokens.mark_expiry_warned(str(token["id"]), now)
        warned.append(str(token["id"]))
    return {"status": "ok", "warned": warned, "resolved": resolved}
