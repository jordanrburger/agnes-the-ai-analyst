from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

INFO_KIND = "app_notice"
NEEDS_YOU_KIND = "app_notice_needs_you"
KINDS = (INFO_KIND, NEEDS_YOU_KIND)
TARGET_TYPE = "data_app_notification"
KEY_MAX = 100
TITLE_MAX = 200
BODY_MAX = 380
SEVERITIES = ("info", "warning", "critical")
RECIPIENTS = ("owner", "admins")
CLOSED_BY_APP = "The app closed this"
APP_DELETED = "The app was deleted"
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")
_TAB = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class NotificationError(Exception):
    def __init__(self, code: str, status: int = 422, detail: Mapping[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = dict(detail or {})


def check_key(key: str) -> str:
    if not isinstance(key, str) or len(key) > KEY_MAX or ".." in key or not _KEY.fullmatch(key):
        raise NotificationError("notification_key_invalid", detail={"max_chars": KEY_MAX})
    return key


def _text(value: Any, limit: int, field: str, *, required: bool) -> str | None:
    if value is None or value == "":
        if required:
            raise NotificationError("notification_invalid", detail={"field": field})
        return None
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise NotificationError("notification_invalid", detail={"field": field, "max_chars": limit})
    text = " ".join(_CONTROL.sub("", value).split())
    if required and not text:
        raise NotificationError("notification_invalid", detail={"field": field})
    return text or None


def normalise(raw: Mapping[str, Any]) -> dict[str, Any]:
    severity = raw.get("severity", "info")
    if severity not in SEVERITIES:
        raise NotificationError("notification_invalid", detail={"field": "severity", "allowed": list(SEVERITIES)})
    to = raw.get("to", "owner")
    if to not in RECIPIENTS:
        raise NotificationError("notification_invalid", detail={"field": "to", "allowed": list(RECIPIENTS)})
    tab = raw.get("tab")
    if tab is not None and (not isinstance(tab, str) or not _TAB.fullmatch(tab)):
        raise NotificationError("notification_invalid", detail={"field": "tab"})
    return {
        "title": _text(raw.get("title"), TITLE_MAX, "title", required=True),
        "body": _text(raw.get("body"), BODY_MAX, "body", required=False),
        "severity": severity,
        "to": to,
        "tab": tab,
        "needs_you": bool(raw.get("needs_you", False)),
    }


def event_key(app_id: str, key: str) -> str:
    return f"app_notice:{app_id}:{key}"


def target_id(app_id: str, key: str) -> str:
    return f"{app_id}:{key}"


def href(slug: str, tab: str | None) -> str:
    base = f"/apps/view/{quote(slug, safe='')}"
    return f"{base}?tab={quote(tab, safe='')}" if tab else base


def recipients(row: Mapping[str, Any], to: str) -> list[str]:
    from app.auth.elevation import admin_reach
    from app.notifications import admin_recipients
    from src.repositories import users_repo
    from src.service_accounts import is_person

    owner_id = str(row["owner_user_id"])
    owner = users_repo().get_by_id(owner_id)
    if to == "owner":
        return [owner_id] if owner and is_person(owner) and owner.get("active", True) is not False else []
    if not admin_reach(owner_id):
        raise NotificationError(
            "notification_admins_not_allowed",
            status=403,
            detail={"message": "Only an app owned by an admin may notify the admins."},
        )
    return [str(admin["id"]) for admin in admin_recipients()]


def _item(row: Mapping[str, Any], key: str, fields: Mapping[str, Any]) -> dict[str, Any]:
    body = fields.get("body")
    prefix = f"{row['name']} · {fields['severity']}"
    return {
        "kind": NEEDS_YOU_KIND if fields["needs_you"] else INFO_KIND,
        "title": fields["title"],
        "body": f"{prefix}: {body}" if body else prefix,
        "url": href(row["slug"], fields.get("tab")),
        "event_key": event_key(row["id"], key),
        "target_type": TARGET_TYPE,
        "target_id": target_id(row["id"], key),
    }


def send(row: Mapping[str, Any], key: str, fields: Mapping[str, Any]) -> int:
    from app.notifications import publish_notification
    from src.repositories import data_apps_repo

    users = recipients(row, fields["to"])
    item = _item(row, key, fields)
    for user_id in users:
        publish_notification(user_id, item, reopen=True, quiet_repeat=True)
    if data_apps_repo().get(row["id"]) is None:
        close_all(row)
        raise NotificationError("data_app_not_found", status=404)
    return len(users)


def close(row: Mapping[str, Any], key: str) -> None:
    from app.notifications import resolve_target_notifications

    for kind in KINDS:
        resolve_target_notifications(kind, TARGET_TYPE, target_id(row["id"], key), CLOSED_BY_APP)


def close_all(row: Mapping[str, Any], resolution: str = APP_DELETED) -> None:
    from app.notifications import resolve_target_notifications
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

    try:
        repo = notifications_inbox_repo()
    except RequiresPostgresBackend:
        return
    prefix = f"{row['id']}:"
    for kind in KINDS:
        targets = {tid for _, tid in repo.open_target_pairs(kind, TARGET_TYPE, target_prefix=prefix)}
        for tid in sorted(targets):
            resolve_target_notifications(kind, TARGET_TYPE, tid, resolution)


def close_after_transfer(row: Mapping[str, Any], new_owner_id: str, resolution: str) -> None:
    from app.auth.elevation import admin_reach
    from app.notifications import admin_recipients, resolve_target_notifications
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

    try:
        repo = notifications_inbox_repo()
    except RequiresPostgresBackend:
        return
    former = str(row["owner_user_id"])
    keep = {str(new_owner_id)}
    if admin_reach(str(new_owner_id)):
        keep |= {str(admin["id"]) for admin in admin_recipients()}
    prefix = f"{row['id']}:"
    for kind in KINDS:
        for holder, tid in repo.open_target_pairs(kind, TARGET_TYPE, target_prefix=prefix):
            if str(holder) not in keep or str(holder) == former:
                resolve_target_notifications(kind, TARGET_TYPE, tid, resolution, user_id=str(holder))
