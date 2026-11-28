from __future__ import annotations

import base64
import binascii
import logging
import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app.auth.dependencies import require_session_or_user_pat
from app.middleware.frame_embedding import frame_url_for
from app.notifications import (
    NEEDS_YOU_KINDS,
    UPKEEP_KINDS,
    admin_signal_count,
    agent_attention_count,
    inbox_reason,
    is_upkeep,
    needs_you,
)
from app.services.admin_queue_notify import keep_acronyms
from src.request_memo import memoized, request_memo
from src.store_naming import humanize_name

Section = Literal["needs_you", "updates"]

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/notifications", tags=["notifications"])

MAX_LIMIT = 200

_caller = require_session_or_user_pat(allow_stack_surface=True)


class NotificationItem(BaseModel):
    id: str
    kind: str
    title: str
    body: str | None = None
    url: str | None = None
    frame_url: str | None = None
    reason: str
    target_type: str | None = None
    target_id: str | None = None
    created_at: datetime
    read_at: datetime | None = None
    resolved_at: datetime | None = None
    resolution: str | None = None
    resolved_by_you: bool = False
    needs_you: bool = False
    upkeep: bool = False
    deadline: datetime | None = None


class NotificationList(BaseModel):
    items: list[NotificationItem]
    next_cursor: str | None = None


class UnreadCount(BaseModel):
    count: int
    needs_you: int = 0
    needs_you_new: int = 0
    needs_you_badge: int = 0
    needs_fixing: int = 0
    needs_you_new_as_of: int | None = None
    updates_unread: int = 0
    agents_need_you: int | None = None
    admin_signals: int | None = None


class MarkedRead(BaseModel):
    id: str
    read: bool


class MarkedAllRead(BaseModel):
    marked: int


class DeletedCount(BaseModel):
    deleted: int


def _repo() -> Any:
    from src.repositories import notifications_inbox_repo

    return notifications_inbox_repo()


def _encode_cursor(created_at: datetime, notification_id: str) -> str:
    raw = f"{created_at.isoformat()}|{notification_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        stamp, _, notification_id = base64.urlsafe_b64decode(padded.encode()).decode().partition("|")
        created_at = datetime.fromisoformat(stamp)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="invalid_cursor") from exc
    if not notification_id or created_at.tzinfo is None:
        raise HTTPException(status_code=400, detail="invalid_cursor")
    return created_at, notification_id


def _own_resolution(row: dict[str, Any], caller_id: str) -> tuple[str | None, bool]:
    resolution = row.get("resolution")
    if not resolution or row.get("resolved_by") != caller_id:
        return resolution, False
    verb, separator, _ = resolution.partition(" by ")
    return (f"{verb} by you" if separator else resolution), True


_STORE_TITLES = {"store_submission", "store_submissions"}


def _title(row: dict[str, Any]) -> str:
    title = row["title"]
    if row["kind"] in _STORE_TITLES or row.get("target_type") in _STORE_TITLES:
        if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", title):
            return humanize_name(title)
        return keep_acronyms(title)
    return title


def _url(row: dict[str, Any]) -> str | None:
    from src.workflows.approvals import APPROVAL_KIND, APPROVAL_TARGET, approval_url

    if row["kind"] == APPROVAL_KIND and row.get("target_type") == APPROVAL_TARGET and row.get("target_id"):
        return approval_url(str(row["target_id"]))
    return row.get("url")


def _pin_description(owner_id: str, pin_id: str, user: dict) -> str:
    from app.api.home_pins import _view
    from src.repositories import home_pins_repo

    pins = memoized(("inbox_owner_pins", owner_id), lambda: home_pins_repo().list_for_user(owner_id))
    pin = next((row for row in pins if row["id"] == pin_id), None)
    if not pin:
        return ""
    return memoized(("inbox_pin_description", pin_id), lambda: (_view(user, pin).query_description or "").strip())


def _number_name(indicator: dict[str, Any], owner_id: str | None, user: dict) -> str:
    pin_id = (indicator.get("source") or {}).get("_home_pin_id")
    if pin_id and owner_id:
        described = _pin_description(owner_id, pin_id, user)
        if described and len(described) <= 40:
            return described
    words = " ".join(re.sub(r"[_-]+", " ", indicator.get("name") or "").split())
    return words[:1].upper() + words[1:] if words else "A number"


def _monitoring_text(row: dict[str, Any], user: dict, evaluations: dict[str, dict]) -> tuple[str, str] | None:
    if row.get("target_type") != "monitoring_finding" or not row.get("target_id"):
        return None
    from app.services.monitoring import _finding
    from src.monitoring.authority import may_read_set
    from src.monitoring.schemas import MonitoringRefused
    from src.repositories import monitoring_repo, users_repo

    try:
        finding = _finding(str(row["target_id"]), user, evaluations)
    except (HTTPException, MonitoringRefused):
        return None
    repo = monitoring_repo()
    indicator = (
        memoized(("inbox_indicator", finding["indicator_id"]), lambda: repo.get_indicator(finding["indicator_id"]))
        or {}
    )
    checked = memoized(("inbox_set", finding["set_id"]), lambda: repo.get_set(finding["set_id"])) or {}
    if checked and not memoized(("inbox_set_readable", checked["id"]), lambda: may_read_set(checked, user)):
        return None
    body = finding["headline"].strip().rstrip(".")
    if checked.get("scope") == "shared":
        body += f" · From {checked['name']}"
        if checked.get("owner_user_id") != user["id"]:
            owner = (
                memoized(
                    ("inbox_user", checked["owner_user_id"]), lambda: users_repo().get_by_id(checked["owner_user_id"])
                )
                or {}
            )
            owner_name = (owner.get("name") or "").strip() or (owner.get("email") or "").split("@")[0]
            if owner_name:
                body += f" · {owner_name}"
    name = _number_name(indicator, checked.get("owner_user_id"), user)
    return f"{name} {'needed' if row.get('resolved_at') else 'needs'} attention", body


def _item(
    row: dict[str, Any],
    caller_id: str,
    user: dict | None = None,
    evaluations: dict[str, dict] | None = None,
    *,
    withhold_refused: bool = False,
) -> NotificationItem:
    resolution, by_you = _own_resolution(row, caller_id)
    url = _url(row)
    projected: tuple[str, str | None] | None = (
        _monitoring_text(row, user, {} if evaluations is None else evaluations) if user else None
    )
    if projected is None and withhold_refused and row.get("target_type") == "monitoring_finding":
        projected = (f"A number {'needed' if row.get('resolved_at') else 'needs'} attention", None)
    return NotificationItem(
        id=row["id"],
        kind=row["kind"],
        title=projected[0] if projected else _title(row),
        body=projected[1] if projected else row.get("body"),
        url=url,
        frame_url=frame_url_for(url),
        reason=inbox_reason(row["kind"]),
        target_type=row.get("target_type"),
        target_id=row.get("target_id"),
        created_at=row["created_at"],
        read_at=row.get("read_at"),
        resolved_at=row.get("resolved_at"),
        resolution=resolution,
        resolved_by_you=by_you,
        needs_you=needs_you(row),
        upkeep=is_upkeep(row),
        deadline=row.get("expires_at"),
    )


@router.get("", response_model=NotificationList)
def list_notifications(
    unread: bool = Query(False, description="Only unread items"),
    limit: int = Query(50, ge=1, le=MAX_LIMIT),
    before: str | None = Query(None, description="Cursor from a previous page's next_cursor"),
    section: Section | None = Query(
        None, description="needs_you: work still waiting on you; updates: everything else. Omit for both."
    ),
    user: dict = Depends(_caller),
    repo: Any = Depends(_repo),
) -> NotificationList:
    """Your notification inbox, most recent activity first.

    Only your own items. Page with ``before=<next_cursor>``; ``next_cursor``
    is null on the last page. Each item says why you got it (``reason``)
    and, when there is one, where to act (``url``). ``resolved_at`` is set
    once the work behind the item was handled, by you or someone else
    (``resolution`` then reads "... by you" and ``resolved_by_you`` is true
    when it was you); a
    handled item no longer counts as unread, ``unread=true`` leaves it out,
    and it sorts by when it was handled.
    ``needs_you`` is true while the item asks you to do something that is not
    done yet; reading it does not change that, only handling the work does.
    """
    cursor = _decode_cursor(before) if before else None
    rows = repo.list_for_user(
        user["id"],
        unread_only=unread,
        limit=limit,
        before=cursor,
        section=section,
        needs_you_kinds=sorted(NEEDS_YOU_KINDS),
    )
    last = rows[-1] if len(rows) == limit else None
    next_cursor = _encode_cursor(last["resolved_at"] or last["created_at"], last["id"]) if last else None
    evaluations: dict[str, dict] = {}
    with request_memo():
        items = [_item(r, user["id"], user, evaluations) for r in rows]
    return NotificationList(items=items, next_cursor=next_cursor)


def _cached_admin_signals(user: dict) -> int | None:
    from app.auth.access import is_admin_session
    from app.services.admin_dashboard import needs_fixing_if_cached

    if needs_fixing_if_cached() is None:
        return None
    try:
        admin = is_admin_session(user)
    except Exception:
        logger.warning("admin check for the unread count failed for %s", user.get("id"), exc_info=True)
        return None
    if not admin:
        return None
    return admin_signal_count(user, wait=False)


@router.get("/unread-count", response_model=UnreadCount, response_model_exclude_none=True)
def unread_count(user: dict = Depends(_caller), repo: Any = Depends(_repo)) -> UnreadCount:
    """What the bell shows.

    ``count`` is every unread, unhandled notification. ``needs_you`` is how many things wait on you by name,
    read or not, one per row. Shared workspace upkeep (admin queues, service problems; ``upkeep`` on the item)
    stays listed in Needs you but never counts here: ``needs_fixing`` counts it instead, one per queue.
    ``needs_you_new`` is how many of your own items arrived or came back since you last called ``POST /seen``,
    and ``needs_you_badge`` the same without roll-up rows, for an app icon. ``updates_unread`` counts unread
    items that ask nothing of you. ``agents_need_you`` is the agent runs waiting on you; Home adds it to
    ``needs_you``. ``admin_signals``, for an admin, is the admin checks with something to fix: workspace
    upkeep, never added to ``needs_you``. It is left out until the admin checks have been worked out once,
    so this poll never runs them itself. ``needs_you_new_as_of`` is the database statement time in epoch
    milliseconds of the read that counted ``needs_you_new`` and ``needs_you_badge``, so a client can drop an
    older count.
    """
    counts = repo.counts(user["id"], sorted(NEEDS_YOU_KINDS), sorted(UPKEEP_KINDS))
    return UnreadCount(
        count=counts["unread"],
        needs_you=counts["needs_you"],
        needs_you_new=counts["needs_you_new"],
        needs_you_badge=counts["needs_you_badge"],
        needs_fixing=counts["needs_fixing"],
        needs_you_new_as_of=counts["needs_you_new_as_of"],
        updates_unread=counts["updates_unread"],
        agents_need_you=agent_attention_count(user["id"]),
        admin_signals=_cached_admin_signals(user),
    )


@router.get("/{notification_id}", response_model=NotificationItem)
def get_notification(
    notification_id: str, user: dict = Depends(_caller), repo: Any = Depends(_repo)
) -> NotificationItem:
    """One of your notifications, as the list shows it.

    For a client that opens a push notification. ``deadline`` is when the request stops accepting an answer, when it
    has one. An id that is not yours, or an item your inbox does not show (deleted, expired, not shown yet), answers
    ``404``.
    """
    row = repo.get_for_user(user["id"], notification_id)
    if row is None:
        raise HTTPException(status_code=404, detail="notification_not_found")
    return _item(row, user["id"], user, {}, withhold_refused=True)


@router.post("/seen", status_code=204, response_class=Response)
def mark_inbox_seen(user: dict = Depends(_caller), repo: Any = Depends(_repo)) -> Response:
    """Record that you have just looked at your Inbox.

    Only the "new" badge on the bell moves: items stay unread and keep
    waiting on you. An item that comes back after being handled counts as
    new again.
    """
    repo.mark_seen(user["id"])
    return Response(status_code=204)


@router.post("/read-all", response_model=MarkedAllRead)
def mark_all_read(
    section: Section | None = Query(None, description="Only this section; omit for every notification"),
    user: dict = Depends(_caller),
    repo: Any = Depends(_repo),
) -> MarkedAllRead:
    """Mark every notification you had when you asked as read.

    Items that arrive while this runs stay unread. With ``section=updates``
    work that still waits on you is left alone; ``section=needs_you`` records
    that you have looked at it without handling anything.
    """
    return MarkedAllRead(
        marked=repo.mark_all_read(user["id"], section=section, needs_you_kinds=sorted(NEEDS_YOU_KINDS))
    )


@router.post("/{notification_id}/read", response_model=MarkedRead)
def mark_read(notification_id: str, user: dict = Depends(_caller), repo: Any = Depends(_repo)) -> MarkedRead:
    """Mark one of your notifications as read. Repeating it changes nothing."""
    if not repo.mark_read(user["id"], notification_id):
        raise HTTPException(status_code=404, detail="notification_not_found")
    return MarkedRead(id=notification_id, read=True)


@router.post("/{notification_id}/unread", response_model=MarkedRead)
def mark_unread(notification_id: str, user: dict = Depends(_caller), repo: Any = Depends(_repo)) -> MarkedRead:
    """Mark one of your notifications as unread again. Repeating it changes nothing."""
    if not repo.mark_unread(user["id"], notification_id):
        raise HTTPException(status_code=404, detail="notification_not_found")
    return MarkedRead(id=notification_id, read=False)


@router.delete("/{notification_id}", status_code=204, response_class=Response)
def delete_notification(notification_id: str, user: dict = Depends(_caller), repo: Any = Depends(_repo)) -> Response:
    """Delete one of your notifications.

    Work that still waits on you cannot be deleted: it answers ``409`` until
    the work is handled, after which the item is an update like any other.
    """
    outcome = repo.delete(user["id"], notification_id, sorted(NEEDS_YOU_KINDS))
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="notification_not_found")
    if outcome == "needs_you":
        raise HTTPException(
            status_code=409, detail="This still needs you, so it cannot be deleted until it is handled."
        )
    return Response(status_code=204)


@router.delete("", response_model=DeletedCount)
def delete_read_updates(
    section: Literal["updates"] = Query(..., description="Only updates can be deleted in bulk"),
    read: bool = Query(..., description="Must be true: only read updates are deleted"),
    user: dict = Depends(_caller),
    repo: Any = Depends(_repo),
) -> DeletedCount:
    """Delete every update you have already read. Work that waits on you and unread updates are kept."""
    if not read:
        raise HTTPException(status_code=400, detail="Only read updates can be deleted in bulk: pass read=true.")
    return DeletedCount(deleted=repo.delete_read_updates(user["id"], sorted(NEEDS_YOU_KINDS)))
