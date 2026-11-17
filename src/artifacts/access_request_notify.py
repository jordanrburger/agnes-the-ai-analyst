from __future__ import annotations

import html
import logging
import re
from datetime import UTC, datetime

from src.notification_wording import person_name, row_body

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


def notify_base_url() -> str:
    from app.auth.public_url import pinned_public_base_url, public_base_url, shareable_origin

    return pinned_public_base_url() or shareable_origin() or public_base_url()


def _review_url(artifact_id: str) -> str:
    return f"{notify_base_url()}/artifacts/{artifact_id}#access-requests"


SHARE_ROLES: tuple[tuple[str, str], ...] = (("reader", "Reader"), ("commenter", "Commenter"), ("editor", "Editor"))


def _decision_url(request_id: str, query: str = "") -> str:
    from urllib.parse import quote

    suffix = f"?{query}" if query else ""
    return f"{notify_base_url()}/artifacts/access-requests/{quote(request_id, safe='')}{suffix}"


def _share_links(request_id: str) -> list[tuple[str, str]]:
    links = [(f"Share as {label}", _decision_url(request_id, f"role={role}")) for role, label in SHARE_ROLES]
    return [*links, ("Decline", _decision_url(request_id, "decision=decline"))]


def _owner_share_email_html(name: str, email: str, title: str, message: str, request_id: str, settings: str) -> str:
    body = (
        f"<p><strong>{html.escape(name)}</strong> ({html.escape(email)}) requests access to “{html.escape(title)}”.</p>"
    )
    if message:
        body += f'<blockquote style="white-space:pre-wrap">{html.escape(message[:EXCERPT_MAX])}</blockquote>'
    buttons = " ".join(
        f'<a href="{html.escape(url)}" style="display:inline-block;padding:8px 14px;margin:0 6px 6px 0;'
        f"border-radius:6px;background:{'#1a73e8' if index == 0 else '#e8eef9'};"
        f'color:{"#ffffff" if index == 0 else "#1a3d7c"};text-decoration:none;font-weight:600">'
        f"{html.escape(label)}</a>"
        for index, (label, url) in enumerate(_share_links(request_id))
    )
    body += f"<p>{buttons}</p>"
    body += "<p>Each button opens the request, where one more click shares or declines. Nothing changes until then.</p>"
    return body + f'<p><a href="{html.escape(settings)}">Open sharing settings</a></p>'


def _owner_share_plain_text(name: str, email: str, title: str, message: str, request_id: str, settings: str) -> str:
    lines = [f"{name} ({email}) requests access to “{title}”."]
    if message:
        lines.append(message[:EXCERPT_MAX])
    lines.extend(f"{label}: {url}" for label, url in _share_links(request_id))
    lines.append(f"Open sharing settings: {settings}")
    return "\n\n".join(lines)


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
    from src.artifacts.access_requests import quick_share_enabled, resolve_owner_notice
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
    quick_share = quick_share_enabled()
    url = _decision_url(request["id"]) if quick_share else _review_url(artifact["id"])
    inbox_url = (
        f"/artifacts/access-requests/{request['id']}" if quick_share else f"/artifacts/{artifact['id']}#access-requests"
    )

    publish_notification(
        str(owner_id),
        {
            "kind": "artifact_access_request",
            "artifact_id": artifact["id"],
            "request_id": request["id"],
            "url": inbox_url,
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

    if quick_share:
        settings = f"{_review_url(artifact['id']).rsplit('#', 1)[0]}#pd-access"
        text = _owner_share_plain_text(name, email, title, message, request["id"], settings)
        html_body = _owner_share_email_html(name, email, title, message, request["id"], settings)
    else:
        text = _owner_plain_text(name, email, title, message, url)
        html_body = _owner_email_html(name, email, title, message, url)
    send_user_email(owner, f"{name} requests access to “{title}”", text, html_body)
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
    from src.artifacts.share_notify import send_user_chat, send_user_email
    from src.repositories import users_repo

    requester = users_repo().get_by_id(request["requester_user_id"])
    if requester is None or requester.get("active") is False:
        return
    try:
        publish_notification(
            str(requester["id"]),
            {
                "kind": "artifact_access_request_declined",
                "title": "Access request",
                "body": "Declined",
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
