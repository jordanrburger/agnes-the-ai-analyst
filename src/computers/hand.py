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
            "on_its_screen": _held_for_request(row),
        }
    return {"held": bool(row.get("held_by_user_id")), "held_at": _iso(row.get("held_at")), "hand_request": request}


def _held_for_request(row: dict[str, Any]) -> bool:
    profile = held_profile(row)
    if not profile:
        return False
    return _asking_profile(row) == profile


def hold(row: dict[str, Any], user: dict[str, Any], display: str | None = None) -> dict[str, Any]:
    if row.get("held_by_user_id"):
        return row
    if display:
        target = _screen_on(row, display)
    else:
        profile = _asking_profile(row)
        target = _screen_of(row, profile) if profile else None
    updated = computers_repo().update(
        row["id"],
        held_by_user_id=str(user["id"]),
        held_at=datetime.now(UTC),
        held_profile=_profile_of(target) if target else None,
    )
    if target is None:
        _start_owner_browser(updated)
    _audit_hold(row, user, target)
    return updated


def _audit_hold(row: dict[str, Any], user: dict[str, Any], target: dict[str, Any] | None) -> None:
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


def _profile_of(screen: dict[str, Any]) -> str:
    from src.computers import screens

    return screens.profile_key(screen.get("agent_id"))


def _screen_on(row: dict[str, Any], display: str) -> dict[str, Any] | None:
    from src.computers import screens
    from src.computers.config import browser_enabled

    if not browser_enabled():
        return None
    return next((item for item in screens.screens_for(row) if item.get("display") == display), None)


def _asking_profile(row: dict[str, Any]) -> str | None:
    from src.computers.config import browser_enabled

    session_id = row.get("hand_request_session_id")
    if not session_id or not row.get("hand_requested_at") or not browser_enabled():
        return None
    from src.computers import screens

    return screens.profile_for_session(str(session_id))


def _screen_of(row: dict[str, Any], profile: str) -> dict[str, Any] | None:
    from src.computers import screens

    for item in screens.screens_for(row):
        if screens.profile_key(item.get("agent_id")) == profile:
            return item
    return None


def held_profile(row: dict[str, Any]) -> str | None:
    from src.computers.config import browser_enabled

    if not row.get("held_by_user_id") or not browser_enabled():
        return None
    return row.get("held_profile") or None


def held_screen(row: dict[str, Any]) -> dict[str, Any] | None:
    from src.computers.config import browser_enabled

    profile = held_profile(row)
    if not profile or not browser_enabled():
        return None
    return _screen_of(row, profile)


def hand_back(row: dict[str, Any], user: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    profile = held_profile(row)
    screen = _screen_of(row, profile) if profile else None
    asking = _asking_profile(row) if row.get("hand_requested_at") else None
    answers_request = profile is None or asking is None or asking == profile
    session_id = row.get("hand_request_session_id") if answers_request else None
    if session_id is None and screen is not None:
        session_id = screen.get("session_id")
    cleared: dict[str, Any] = {"held_by_user_id": None, "held_at": None, "held_profile": None}
    if answers_request:
        cleared.update(dict.fromkeys(_REQUEST_FIELDS))
    updated = computers_repo().update(row["id"], **cleared)
    recording_id = _stop_recording(row["id"])
    if profile is None and row.get("held_by_user_id"):
        _request_capture(row["id"])
    write_audit(
        user_email=user["email"],
        action="computer.hand_back",
        details={"computer_id": row["id"], "resumes": bool(session_id), "recording_id": recording_id},
        user_id=user["id"],
    )
    if answers_request:
        _resolve(row, "Handed back")
    return updated, session_id


def _request_capture(computer_id: str) -> None:
    from src.computers.config import browser_enabled

    if not browser_enabled():
        return
    from src.computers import login_store

    try:
        login_store.request_capture(computer_id)
    except Exception:
        logger.warning("computer %s: the login store capture was not requested", computer_id, exc_info=True)


def _start_owner_browser(row: dict[str, Any]) -> None:
    from src.computers import screens
    from src.computers.config import browser_enabled

    if not browser_enabled():
        screens.forget_owner_browser(row)
        return
    screens.start_owner_browser(row)


def _stop_recording(computer_id: str) -> str | None:
    from src.computers import teach
    from src.computers.config import browser_enabled

    if not browser_enabled():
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


def reopen_target(row: dict[str, Any], requested_at: str | None) -> str:
    from src.computers.errors import ComputerError

    if not row.get("hand_requested_at") or _iso(row.get("hand_requested_at")) != requested_at:
        raise ComputerError(409, "hand_request_replaced", "That request was answered or replaced by a newer one.")
    if row.get("held_by_user_id"):
        raise ComputerError(409, "computer_held", "Hand the screen back before asking the agent to open the page again.")
    session_id = row.get("hand_request_session_id")
    if not session_id:
        raise ComputerError(409, "hand_request_without_conversation", "No conversation is waiting on that request.")
    return str(session_id)


def close_reopened(row: dict[str, Any], user: dict[str, Any], requested_at: str | None) -> dict[str, Any]:
    fresh = computers_repo().get(row["id"]) or row
    if _iso(fresh.get("hand_requested_at")) != requested_at or fresh.get("held_by_user_id"):
        return fresh
    updated = computers_repo().update(row["id"], **dict.fromkeys(_REQUEST_FIELDS))
    write_audit(
        user_email=user["email"],
        action="computer.hand_back",
        details={"computer_id": row["id"], "resumes": True, "reopen": True},
        user_id=user["id"],
    )
    _resolve(fresh, "Asked again")
    return updated


def reopen_text() -> str:
    return (
        "Your browser closed while you waited for my hand, so I could not do that step. Open the page again "
        "where you stopped, get back to that step, then call computer_request_person again and end your turn."
    )


def resume_text(note: str) -> str:
    text = " ".join(note.split())[:NOTE_MAX]
    base = "I handed the computer back to you. Carry on with the task where you stopped."
    return f"{base} {text}" if text else base
