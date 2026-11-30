from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from src.data_apps.views import ViewsDeclaration

logger = logging.getLogger(__name__)

INBOX_KIND = "data_app_signal"
TARGET_TYPE = "data_app_signal"
MAX_SIGNALS = 200
SIGNAL_ID_MAX = 100
TITLE_MAX = 200
BODY_MAX = 500
SEVERITIES = ("info", "warning", "critical")
RESOLVED_BY_APP = "The app no longer reports this"
UNFOLLOWED = "You stopped following this kind of signal"
_SIGNAL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")


class SignalError(Exception):
    def __init__(self, code: str, detail: Mapping[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.detail = dict(detail or {})


def _text(value: Any, limit: int, field: str, index: int, *, required: bool) -> str | None:
    if value is None or value == "":
        if required:
            raise SignalError("signal_invalid", {"field": field, "index": index})
        return None
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise SignalError("signal_invalid", {"field": field, "index": index, "max_chars": limit})
    text = " ".join(value.split())
    if required and not text:
        raise SignalError("signal_invalid", {"field": field, "index": index})
    return text or None


def normalise(raw: Any, declaration: ViewsDeclaration) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise SignalError("signals_invalid", {"expected": "a list of signals"})
    if len(raw) > MAX_SIGNALS:
        raise SignalError("too_many_signals", {"max": MAX_SIGNALS})
    tab_ids = {t.id for t in declaration.tabs}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SignalError("signal_invalid", {"index": index})
        signal_id = item.get("id")
        if not isinstance(signal_id, str) or len(signal_id) > SIGNAL_ID_MAX or not _SIGNAL_ID.fullmatch(signal_id):
            raise SignalError("signal_invalid", {"field": "id", "index": index})
        if signal_id in seen:
            raise SignalError("signal_duplicate", {"id": signal_id})
        seen.add(signal_id)
        kind = item.get("kind")
        if not isinstance(kind, str) or declaration.get_signal_kind(kind) is None:
            raise SignalError(
                "signal_kind_unknown",
                {"id": signal_id, "kind": kind, "declared": [k.kind for k in declaration.signals]},
            )
        severity = item.get("severity", "warning")
        if severity not in SEVERITIES:
            raise SignalError("signal_invalid", {"field": "severity", "index": index, "allowed": list(SEVERITIES)})
        tab = item.get("tab")
        if tab is not None and tab not in tab_ids:
            raise SignalError("signal_tab_unknown", {"id": signal_id, "tab": tab})
        out.append(
            {
                "signal_id": signal_id,
                "kind": kind,
                "severity": severity,
                "title": _text(item.get("title"), TITLE_MAX, "title", index, required=True),
                "body": _text(item.get("body"), BODY_MAX, "body", index, required=False),
                "tab_id": tab,
            }
        )
    return out


def event_key(app_id: str, signal_id: str) -> str:
    return f"{INBOX_KIND}:{app_id}:{signal_id}"


def target_id(app_id: str, signal_id: str) -> str:
    return f"{app_id}:{signal_id}"


def href(slug: str, tab_id: str | None) -> str:
    base = f"/apps/view/{quote(slug, safe='')}"
    return base if not tab_id else f"{base}?tab={quote(tab_id, safe='')}"


def _item(row: Mapping[str, Any], signal: Mapping[str, Any]) -> dict[str, Any]:
    body = signal.get("body")
    prefix = f"{row['name']} · {signal['severity']}"
    return {
        "kind": INBOX_KIND,
        "title": signal["title"],
        "body": f"{prefix}: {body}" if body else prefix,
        "url": href(row["slug"], signal.get("tab_id")),
        "event_key": event_key(row["id"], signal["signal_id"]),
        "target_type": TARGET_TYPE,
        "target_id": target_id(row["id"], signal["signal_id"]),
    }


def followed_kinds(row: Mapping[str, Any], user_id: str, follow: Mapping[str, Any] | None, declared: list[str]):
    if follow is None:
        return set(declared) if user_id == row.get("owner_user_id") else set()
    kinds = follow.get("kinds")
    return set(declared) if kinds is None else set(kinds) & set(declared)


def _recipients(row: Mapping[str, Any], declaration: ViewsDeclaration) -> dict[str, set[str]]:
    from app.auth.data_app_viewer import can_view_data_app
    from src.repositories import data_app_signals_repo

    declared = [k.kind for k in declaration.signals]
    follows = {f["user_id"]: f for f in data_app_signals_repo().list_follows(row["id"])}
    candidates = set(follows) | {row["owner_user_id"]}
    out: dict[str, set[str]] = {}
    for user_id in candidates:
        kinds = followed_kinds(row, user_id, follows.get(user_id), declared)
        if kinds and can_view_data_app(user_id, row):
            out[user_id] = kinds
    return out


def publish(row: Mapping[str, Any], declaration: ViewsDeclaration, raw: Any, via: str = "publish") -> dict[str, int]:
    from app.notifications import publish_notification, record_in_inbox, resolve_target_notifications
    from src.repositories import data_app_signals_repo

    signals = normalise(raw, declaration)
    delta = data_app_signals_repo().replace_snapshot(row["id"], signals, via=via)
    recipients = _recipients(row, declaration)
    for signal in delta["resolved"]:
        resolve_target_notifications(
            INBOX_KIND, TARGET_TYPE, target_id(row["id"], signal["signal_id"]), RESOLVED_BY_APP
        )
    for signal in delta["added"]:
        for user_id, kinds in recipients.items():
            if signal["kind"] in kinds:
                publish_notification(user_id, _item(row, signal), reopen=True)
    for signal in delta["changed"]:
        for user_id, kinds in recipients.items():
            if signal["kind"] in kinds:
                record_in_inbox(user_id, _item(row, signal), reopen=True)
            else:
                resolve_target_notifications(
                    INBOX_KIND,
                    TARGET_TYPE,
                    target_id(row["id"], signal["signal_id"]),
                    UNFOLLOWED,
                    user_id=user_id,
                )
    return {
        "open": len(signals),
        "added": len(delta["added"]),
        "changed": len(delta["changed"]),
        "resolved": len(delta["resolved"]),
    }


def _answer_signals(body: Any) -> list[Any]:
    raw = body.get("signals") if isinstance(body, dict) else body
    if not isinstance(raw, list):
        raise SignalError("signals_source_answer_invalid", {"expected": "a list of signals or {signals: [...]}"})
    return raw


def refresh(row: Mapping[str, Any], declaration: ViewsDeclaration) -> dict[str, int]:
    from src.data_apps import views_service
    from src.repositories import users_repo

    if not declaration.signals_source:
        raise SignalError("signals_source_not_declared")
    owner = users_repo().get_by_id(row["owner_user_id"])
    if not owner:
        raise SignalError("signals_source_owner_unavailable")
    try:
        result, _ = views_service.run_action(
            row, declaration.signals_source, {}, owner, declaration=declaration, require_read_only=True
        )
    except views_service.ViewAccessError as exc:
        raise SignalError(exc.code, {"status": exc.status, **exc.detail}) from exc
    if not result["ok"] or result["truncated"]:
        raise SignalError(
            "signals_source_failed", {"status_code": result["status_code"], "truncated": result["truncated"]}
        )
    return publish(row, declaration, _answer_signals(result["body"]), via="refresh")


def state_for(row: Mapping[str, Any], declaration: ViewsDeclaration | None, user_id: str) -> dict[str, Any]:
    from src.repositories import data_app_signals_repo

    repo = data_app_signals_repo()
    kinds = [k.public() for k in declaration.signals] if declaration else []
    declared = [k["kind"] for k in kinds]
    follow = repo.get_follow(user_id, row["id"])
    reported = repo.last_reported(row["id"])
    following = sorted(followed_kinds(row, user_id, follow, declared))
    from app.auth.data_app_viewer import can_manage_data_app

    return {
        "app": row["slug"],
        "app_state": row.get("state") or "",
        "app_deployed": bool(row.get("deployed_sha")),
        "can_start": can_manage_data_app(user_id, row),
        "declared": bool(kinds),
        "source": declaration.signals_source if declaration else "",
        "last_reported_at": reported["reported_at"].isoformat() if reported else None,
        "last_reported_via": reported["via"] if reported else None,
        "kinds": kinds,
        "following": following,
        "follows_all": follow is None
        and user_id == row.get("owner_user_id")
        or bool(follow and follow["kinds"] is None),
        "signals": [
            {
                "id": s["signal_id"],
                "kind": s["kind"],
                "severity": s["severity"],
                "title": s["title"],
                "body": s["body"],
                "tab": s["tab_id"],
                "href": href(row["slug"], s["tab_id"]),
                "since": s["created_at"].isoformat(),
            }
            for s in repo.list_signals(row["id"])
        ],
    }


def follow(row: Mapping[str, Any], declaration: ViewsDeclaration, user_id: str, kinds: list[str] | None) -> list[str]:
    from app.notifications import record_in_inbox, resolve_target_notifications
    from src.repositories import data_app_signals_repo

    declared = [k.kind for k in declaration.signals]
    if kinds is not None:
        unknown = sorted(set(kinds) - set(declared))
        if unknown:
            raise SignalError("signal_kind_unknown", {"kind": unknown, "declared": declared})
        kinds = sorted(set(kinds))
    repo = data_app_signals_repo()
    repo.set_follow(user_id, row["id"], kinds)
    wanted = set(declared) if kinds is None else set(kinds)
    for signal in repo.list_signals(row["id"]):
        if signal["kind"] in wanted:
            record_in_inbox(user_id, _item(row, {**signal}), reopen=True)
        else:
            resolve_target_notifications(
                INBOX_KIND,
                TARGET_TYPE,
                target_id(row["id"], signal["signal_id"]),
                UNFOLLOWED,
                user_id=user_id,
            )
    return sorted(wanted)


def purge_app(app_id: str) -> None:
    from app.notifications import resolve_target_notifications
    from src.repositories import RequiresPostgresBackend, data_app_signals_repo

    try:
        repo = data_app_signals_repo()
    except RequiresPostgresBackend:
        return
    for signal in repo.list_signals(app_id):
        resolve_target_notifications(INBOX_KIND, TARGET_TYPE, target_id(app_id, signal["signal_id"]), RESOLVED_BY_APP)
    repo.delete_for_app(app_id)
