from __future__ import annotations

import html
import logging
import re
from datetime import UTC, datetime

from src.notification_wording import person_name, row_body, thing_name

logger = logging.getLogger(__name__)

OWNER_DAILY_NOTIFY_CAP = 20
EXCERPT_MAX = 500
ZERO_WIDTH_SPACE = chr(0x200B)
DECLINED_SENTENCE = "Your access request was declined."

_BARE_DOMAIN_DOT = re.compile(r"(?<=[A-Za-z0-9])\.(?=[A-Za-z]{2,}\b)")


def neutralise_chat(text: str, *, slack: bool = False) -> str:
    value = text or ""
    if len(value) > EXCERPT_MAX:
        value = value[:EXCERPT_MAX] + "…"
    if slack:
        value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    value = value.replace("@", "@" + ZERO_WIDTH_SPACE)
    value = value.replace("://", ":/" + ZERO_WIDTH_SPACE + "/")
    return _BARE_DOMAIN_DOT.sub(ZERO_WIDTH_SPACE + ".", value)


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _one_line(value: str) -> str:
    return " ".join((value or "").split())


def _display_name(user: dict) -> str:
    return _one_line(user.get("name") or user.get("email") or "Someone")


def _review_url(artifact_id: str) -> str:
    from app.auth.public_url import public_base_url

    return f"{public_base_url()}/artifacts/{artifact_id}#access-requests"


def _within_owner_cap(owner_id: str) -> bool:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        used = repo.bump_counter(conn, "access_request_notify", owner_id, _utc_day())
    return used <= OWNER_DAILY_NOTIFY_CAP


def _owner_email_html(name: str, email: str, title: str, message: str, url: str) -> str:
    body = (
        f"<p><strong>{html.escape(name)}</strong> ({html.escape(email)}) requests access to “{html.escape(title)}”.</p>"
    )
    if message:
        body += f'<blockquote style="white-space:pre-wrap">{html.escape(message[:EXCERPT_MAX])}</blockquote>'
    safe_url = html.escape(url)
    return body + f'<p><a href="{safe_url}">Review the request</a></p>'


def _owner_plain_text(name: str, email: str, title: str, message: str, url: str) -> str:
    lines = [f"{name} ({email}) requests access to “{title}”."]
    if message:
        lines.append(message[:EXCERPT_MAX])
    lines.append(url)
    return "\n\n".join(lines)


def _owner_chat_text(name: str, email: str, title: str, message: str, url: str, *, slack: bool) -> str:
    def clean(value: str) -> str:
        return neutralise_chat(value, slack=slack)

    lines = [f"{clean(name)} ({clean(email)}) requests access to “{clean(title)}”."]
    if message:
        lines.append(clean(message))
    lines.append(url)
    return "\n".join(lines)


def notify_owner(request_id: str) -> None:
    try:
        _notify_owner(request_id)
    except Exception:
        logger.warning("access-request: owner notification failed for %s", request_id, exc_info=True)


def _notify_owner(request_id: str) -> None:
    from app.notifications import publish_notification
    from src.artifacts.access_requests import resolve_owner_notice
    from src.artifacts.share_notify import send_user_chat, send_user_email
    from src.repositories import artifact_access_requests_repo, artifacts_repo, users_repo

    request = artifact_access_requests_repo().get(request_id)
    if request is None or request["status"] != "pending":
        return
    artifact = artifacts_repo().get(request["artifact_id"])
    requester = users_repo().get_by_id(request["requester_user_id"])
    if artifact is None or requester is None or requester.get("active") is False:
        return
    if artifact.get("status") == "trashed":
        return
    owner_id = artifact.get("owner_user_id")
    owner = users_repo().get_by_id(owner_id) if owner_id else None
    if owner is None or owner.get("active") is False:
        return

    name = _display_name(requester)
    email = _one_line(requester.get("email") or "")
    title = _one_line(artifact.get("title") or "Untitled")
    message = request.get("message") or ""
    url = _review_url(artifact["id"])

    publish_notification(
        str(owner_id),
        {
            "kind": "artifact_access_request",
            "artifact_id": artifact["id"],
            "request_id": request["id"],
            "url": f"/artifacts/{artifact['id']}#access-requests",
            "title": title,
            "body": row_body("Wants access", person_name(requester)),
            "event_key": f"access_request:{request['id']}:created",
            "target_type": "artifact_access_request",
            "target_id": request["id"],
        },
    )
    current = artifact_access_requests_repo().get(request_id)
    if current is None or current["status"] != "pending":
        resolve_owner_notice(request["id"])
        return
    if not _within_owner_cap(str(owner_id)):
        return

    send_user_email(
        owner,
        f"{name} requests access to “{title}”",
        _owner_plain_text(name, email, title, message, url),
        _owner_email_html(name, email, title, message, url),
    )
    send_user_chat(
        str(owner_id),
        _owner_chat_text(name, email, title, message, url, slack=False),
        unfurl=False,
        slack_text=_owner_chat_text(name, email, title, message, url, slack=True),
    )


def notify_declined(request: dict) -> None:
    try:
        _notify_declined(request)
    except Exception:
        logger.warning("access-request: decline notification failed for %s", request.get("id"), exc_info=True)


def _notify_declined(request: dict) -> None:
    from app.notifications import publish_notification
    from src.repositories import artifacts_repo
    from src.artifacts.share_notify import send_user_chat, send_user_email
    from src.repositories import users_repo

    requester = users_repo().get_by_id(request["requester_user_id"])
    if requester is None or requester.get("active") is False:
        return
    try:
        artifact = artifacts_repo().get(request["artifact_id"]) or {}
        decider_id = request.get("decided_by") or artifact.get("owner_user_id")
        decider = users_repo().get_by_id(decider_id) if decider_id else None
        publish_notification(
            str(requester["id"]),
            {
                "kind": "artifact_access_request_declined",
                "title": thing_name(artifact.get("title"), "Untitled"),
                "body": row_body("Access declined", person_name(decider, "The owner"))
                if decider
                else "Access declined",
                "event_key": f"access_request:{request['id']}:declined",
                "target_type": "artifact_access_request",
                "target_id": request["id"],
            },
        )
    except Exception:
        logger.warning("access-request: decline inbox notice failed for %s", request.get("id"), exc_info=True)
    send_user_email(
        requester,
        "Your access request was declined",
        DECLINED_SENTENCE,
        f"<p>{html.escape(DECLINED_SENTENCE)}</p>",
    )
    send_user_chat(str(requester["id"]), DECLINED_SENTENCE, unfurl=False)
