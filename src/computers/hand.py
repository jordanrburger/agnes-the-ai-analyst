from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.chat.audit import write_audit
from src.repositories import computers_repo

logger = logging.getLogger(__name__)

HAND_KIND = "computer_hand_request"
HAND_TARGET = "computer"
REASON_MAX = 500
NOTE_MAX = 500
_REQUEST_FIELDS = ("hand_request_reason", "hand_request_session_id", "hand_requested_at")


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def state(row: dict[str, Any]) -> dict[str, Any]:
    request = None
    if row.get("hand_requested_at"):
        request = {
            "reason": row.get("hand_request_reason") or "",
            "session_id": row.get("hand_request_session_id"),
            "requested_at": _iso(row.get("hand_requested_at")),
        }
    return {"held": bool(row.get("held_by_user_id")), "held_at": _iso(row.get("held_at")), "hand_request": request}


def hold(row: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    if row.get("held_by_user_id"):
        return row
    target = _requested_screen(row)
    updated = computers_repo().update(row["id"], held_by_user_id=str(user["id"]), held_at=datetime.now(UTC))
    if target is None:
        _start_owner_browser(updated)
    write_audit(
        user_email=user["email"],
        action="computer.hold",
        details={
            "computer_id": row["id"],
            "requested": bool(row.get("hand_requested_at")),
            "agent_screen": target.get("view_path") if target else None,
        },
        user_id=user["id"],
    )
    return updated


def _request_session(row: dict[str, Any]) -> str | None:
    session_id = row.get("hand_request_session_id")
    requested_at = row.get("hand_requested_at")
    if not session_id or not requested_at:
        return None
    held_at = row.get("held_at")
    if row.get("held_by_user_id") and isinstance(held_at, datetime) and isinstance(requested_at, datetime):
        if requested_at > held_at:
            return None
    return str(session_id)


def _requested_screen(row: dict[str, Any]) -> dict[str, Any] | None:
    from src.computers.config import screens_enabled

    session_id = _request_session(row)
    if not session_id or not screens_enabled():
        return None
    from src.computers import screens

    profile = screens.profile_for_session(session_id)
    items = screens.screens_for(row)
    for item in items:
        if item.get("session_id") == session_id:
            return item
    for item in items:
        if screens.profile_key(item.get("agent_id")) == profile:
            return item
    return None


def held_profile(row: dict[str, Any]) -> str | None:
    from src.computers.config import screens_enabled

    if not row.get("held_by_user_id") or not screens_enabled():
        return None
    session_id = _request_session(row)
    if not session_id:
        return None
    from src.computers import screens

    return screens.profile_for_session(session_id)


def held_screen(row: dict[str, Any]) -> dict[str, Any] | None:
    if not row.get("held_by_user_id"):
        return None
    return _requested_screen(row)


def hand_back(row: dict[str, Any], user: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    session_id = row.get("hand_request_session_id")
    cleared = {"held_by_user_id": None, "held_at": None, **dict.fromkeys(_REQUEST_FIELDS)}
    updated = computers_repo().update(row["id"], **cleared)
    recording_id = _stop_recording(row["id"])
    _request_capture(row["id"])
    write_audit(
        user_email=user["email"],
        action="computer.hand_back",
        details={"computer_id": row["id"], "resumes": bool(session_id), "recording_id": recording_id},
        user_id=user["id"],
    )
    _resolve(row, "Handed back")
    return updated, session_id


def _request_capture(computer_id: str) -> None:
    from src.computers.config import screens_enabled

    if not screens_enabled():
        return
    from src.computers import login_store

    try:
        login_store.request_capture(computer_id)
    except Exception:
        logger.warning("computer %s: the login store capture was not requested", computer_id, exc_info=True)


def _start_owner_browser(row: dict[str, Any]) -> None:
    from src.computers.config import screens_enabled

    if not screens_enabled():
        return
    from src.computers import screens

    screens.start_owner_browser(row)


def _stop_recording(computer_id: str) -> str | None:
    from src.computers import teach
    from src.computers.config import teach_enabled

    if not teach_enabled():
        return None
    return teach.stop_for_hand_back(computer_id)


def request_person(row: dict[str, Any], user: dict[str, Any], reason: str, session_id: str | None) -> dict[str, Any]:
    text = " ".join(reason.split())[:REASON_MAX]
    updated = computers_repo().update(
        row["id"],
        hand_request_reason=text,
        hand_request_session_id=session_id,
        hand_requested_at=datetime.now(UTC),
    )
    write_audit(
        user_email=user["email"],
        action="computer.hand_request",
        details={"computer_id": row["id"], "session_id": session_id},
        user_id=user["id"],
    )
    _publish(updated, text)
    if session_id:
        stamp = _iso(updated.get("hand_requested_at")) or ""
        _push(str(row["owner_user_id"]), session_id, f"{row['id']}:{stamp}")
    return updated


def _publish(row: dict[str, Any], reason: str) -> None:
    from app.notifications import publish_notification

    publish_notification(
        str(row["owner_user_id"]),
        {
            "kind": HAND_KIND,
            "title": f"{row.get('name') or 'Your computer'} needs you to take over",
            "event_key": f"{HAND_KIND}:{row['id']}",
            "body": reason,
            "url": f"/computers/{row['id']}",
            "target_type": HAND_TARGET,
            "target_id": row["id"],
        },
        reopen=True,
    )


def _push(owner_id: str, session_id: str, target_id: str) -> None:
    from app.notifications import enqueue_push
    from src.push.service import KIND_HAND, PushIntent

    enqueue_push(owner_id, PushIntent(kind=KIND_HAND, session_id=session_id, target_id=target_id))


def _resolve(row: dict[str, Any], word: str) -> None:
    if not row.get("hand_requested_at"):
        return
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(HAND_KIND, HAND_TARGET, row["id"], word, user_id=str(row["owner_user_id"]))


def resume_text(note: str) -> str:
    text = " ".join(note.split())[:NOTE_MAX]
    base = "I handed the computer back to you. Carry on with the task where you stopped."
    return f"{base} {text}" if text else base
