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


def _decision_url(request_id: str, query: str = "") -> str:
    from urllib.parse import quote

    suffix = f"?{query}" if query else ""
    return f"{notify_base_url()}/artifacts/access-requests/{quote(request_id, safe='')}{suffix}"


def _owner_email(
    name: str, email: str, title: str, message: str, request_id: str, review: str, *, quick_share: bool
) -> tuple[str, str]:
    from app.auth.email_templates import Facts, Quote, Text, compose_email

    blocks: list = [Facts([("From", email)])] if email else []
    if message:
        blocks.append(Quote(name, message[:EXCERPT_MAX]))
    if quick_share:
        commenter = _decision_url(request_id, "role=commenter")
        editor = _decision_url(request_id, "role=editor")
        plain = (
            f"Or share as Commenter: {commenter}\nOr share as Editor: {editor}\n"
            "Nothing changes until you confirm on the request page."
        )
        rich = (
            f'Or share as <a class="x-ink" href="{html.escape(commenter)}" style="color:#0f1115;text-decoration:underline;">Commenter</a>'
            f' · <a class="x-ink" href="{html.escape(editor)}" style="color:#0f1115;text-decoration:underline;">Editor</a>. '
            "Nothing changes until you confirm on the request page."
        )
        blocks.append(Text(plain, rich))
        cta = ("Share as Reader", _decision_url(request_id, "role=reader"))
        secondary: tuple[str, str] | None = ("Decline", _decision_url(request_id, "decision=decline"))
    else:
        cta = ("Review request", review)
        secondary = None
    return compose_email(
        kind="Access request",
        preheader=_one_line(message)[:140] if message else f"{name} wants to read it.",
        heading=f"{name} asks for access to “{title}”",
        blocks=blocks,
        cta=cta,
        secondary=secondary,
        why=f"You're getting this because you own “{title}”.",
    )


def _declined_email() -> tuple[str, str]:
    from app.auth.email_templates import Text, compose_email
    from src.artifacts.access_requests import DECLINE_COOLDOWN

    again = f"You can ask again in {DECLINE_COOLDOWN.days} days from the link you used."
    return compose_email(
        kind="Access request",
        preheader=again,
        heading=DECLINED_SENTENCE,
        blocks=[Text(again, html.escape(again))],
        why="You're getting this because you asked for access to an artifact.",
    )


def _within_owner_cap(owner_id: str) -> bool:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        used = repo.bump_counter(conn, "access_request_notify", owner_id, _utc_day())
    return used <= OWNER_DAILY_NOTIFY_CAP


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

    text, html_body = _owner_email(
        name, email, title, message, request["id"], _review_url(artifact["id"]), quick_share=quick_share
    )
    send_user_email(owner, f"{name} asks for access to “{title}”", text, html_body)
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
    text, html_body = _declined_email()
    send_user_email(requester, "Your access request was declined", text, html_body)
    send_user_chat(str(requester["id"]), DECLINED_SENTENCE, unfurl=False)
