from __future__ import annotations

import html
import logging
from datetime import UTC, datetime
from urllib.parse import urlsplit

from src.artifacts.access_request_notify import EXCERPT_MAX, neutralise_chat, notify_base_url
from src.notification_wording import person_name, row_body

logger = logging.getLogger(__name__)

RECIPIENT_DAILY_NOTIFY_CAP = 20

KIND_OFFER = "artifact_ownership_offer"
KIND_ANSWERED = "artifact_ownership_answered"
TARGET_TYPE = "artifact_ownership_transfer"


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _one_line(value: str) -> str:
    return " ".join((value or "").split())


def _display_name(user: dict) -> str:
    return _one_line(user.get("name") or user.get("email") or "Someone")


def _within_recipient_cap(user_id: str) -> bool:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        used = repo.bump_counter(conn, "ownership_notify", user_id, _utc_day())
    return used <= RECIPIENT_DAILY_NOTIFY_CAP


def _absolute(path: str) -> str:
    return f"{notify_base_url()}{path}"


def _answer_elsewhere(url: str, readable: bool) -> str:
    from app.instance_config import get_instance_name

    site = get_instance_name()
    host = urlsplit(url).netloc
    if host:
        site = f"{site} ({host})"
    where = "Needs you in your Inbox"
    if readable:
        where += " or the banner on the artifact page"
    return f"You can also answer in {site}: open {where}, or use the command agnes artifact transfer list."


def _can_read(user: dict, artifact: dict) -> bool:
    from app.artifacts.access import effective_level

    try:
        return effective_level(user, artifact) is not None
    except Exception:
        return False


def _chat_text(lines: list[str], message: str, url: str, *, slack: bool) -> str:
    parts = [neutralise_chat(line, slack=slack) for line in lines]
    if message:
        parts.append(neutralise_chat(message, slack=slack))
    parts.append(url)
    return "\n".join(parts)


def _offer_email(name: str, title: str, message: str, url: str, readable: bool) -> tuple[str, str]:
    from app.auth.email_templates import Quote, Text, compose_email

    note = (
        f"As owner you decide who can see and edit it. {name} stays on as an Editor. Nothing changes until you accept."
    )
    blocks: list = [Quote(name, message[:EXCERPT_MAX])] if message else []
    elsewhere = _answer_elsewhere(url, readable)
    blocks.extend([Text(note, html.escape(note)), Text(elsewhere, html.escape(elsewhere))])
    return compose_email(
        kind="Ownership",
        preheader=_one_line(message)[:140] if message else "Nothing changes until you accept.",
        heading=f"{name} wants to make you the owner of “{title}”",
        blocks=blocks,
        cta=("Accept ownership", url),
        secondary=("Decline", url),
        why=f"You're getting this because {name} offered you ownership.",
    )


def _outcome_email(name: str, title: str, accepted: bool, url: str) -> tuple[str, str]:
    from app.auth.email_templates import Notice, compose_email

    if accepted:
        heading = f"{name} is now the owner of “{title}”"
        notice = Notice("You're now an Editor of it.", "ok")
    else:
        heading = f"{name} declined ownership of “{title}”"
        notice = Notice("You're still the owner. You can offer it to someone else from its sharing settings.", "warn")
    return compose_email(
        kind="Ownership",
        preheader=notice.text,
        heading=heading,
        blocks=[notice],
        cta=("Open artifact", url),
        why=f"You're getting this because you offered {name} ownership.",
    )


def _deliver(recipient: dict, subject: str, lines: list[str], message: str, url: str, email: tuple[str, str]) -> None:
    from src.artifacts.share_notify import send_user_chat, send_user_email

    if not _within_recipient_cap(str(recipient["id"])):
        return
    send_user_email(recipient, subject, *email)
    send_user_chat(
        str(recipient["id"]),
        _chat_text(lines, message, url, slack=False),
        unfurl=False,
        slack_text=_chat_text(lines, message, url, slack=True),
    )


def notify_target(transfer_id: str) -> None:
    try:
        _notify_target(transfer_id)
    except Exception:
        logger.warning("ownership-offer: notification failed for %s", transfer_id, exc_info=True)


def _notify_target(transfer_id: str) -> None:
    from app.notifications import publish_notification
    from src.artifacts.ownership_offers import resolve_offer_notice
    from src.repositories import artifact_ownership_transfers_repo, artifacts_repo, users_repo

    transfers = artifact_ownership_transfers_repo()
    row = transfers.get(transfer_id)
    if row is None or row["status"] != "pending":
        return
    artifact = artifacts_repo().get(row["artifact_id"])
    sender = users_repo().get_by_id(row["from_user_id"])
    target = users_repo().get_by_id(row["to_user_id"])
    if artifact is None or sender is None or target is None or target.get("active") is False:
        return
    if artifact.get("status") == "trashed":
        return
    name = _display_name(sender)
    title = _one_line(artifact.get("title") or "Untitled")
    message = row.get("message") or ""
    readable = _can_read(target, artifact)
    path = f"/artifacts/{artifact['id']}" if readable else "/inbox"
    publish_notification(
        str(target["id"]),
        {
            "kind": KIND_OFFER,
            "artifact_id": artifact["id"],
            "transfer_id": transfer_id,
            "url": f"/artifacts/{artifact['id']}" if readable else None,
            "title": title,
            "body": row_body("Offers you ownership", person_name(sender)),
            "event_key": f"ownership_transfer:{transfer_id}:offered",
            "target_type": TARGET_TYPE,
            "target_id": transfer_id,
        },
    )
    current = transfers.get(transfer_id)
    if current is None or current["status"] != "pending":
        resolve_offer_notice(transfer_id, "No longer open", None)
        return
    lines = [
        f"{name} offers to make you the owner of “{title}”.",
        "Nothing changes until you accept. You would become the owner of the artifact as it is at that moment.",
    ]
    url = _absolute(path)
    _deliver(
        target,
        f"{name} wants to make you the owner of “{title}”",
        lines,
        message,
        url,
        _offer_email(name, title, message, url, readable),
    )


def notify_outcome(transfer_id: str) -> None:
    try:
        _notify_outcome(transfer_id)
    except Exception:
        logger.warning("ownership-offer: outcome notification failed for %s", transfer_id, exc_info=True)


def _notify_outcome(transfer_id: str) -> None:
    from app.notifications import publish_notification
    from src.repositories import artifact_ownership_transfers_repo, artifacts_repo, users_repo

    row = artifact_ownership_transfers_repo().get(transfer_id)
    if row is None or row["status"] not in ("accepted", "declined"):
        return
    artifact = artifacts_repo().get(row["artifact_id"])
    recipient = users_repo().get_by_id(row["from_user_id"])
    answerer = users_repo().get_by_id(row["to_user_id"])
    if artifact is None or recipient is None or recipient.get("active") is False:
        return
    name = _display_name(answerer or {})
    title = _one_line(artifact.get("title") or "Untitled")
    accepted = row["status"] == "accepted"
    if accepted:
        sentence = f"{name} accepted ownership of “{title}”. You are now an Editor of it."
        event = "Accepted"
    else:
        sentence = f"{name} declined ownership of “{title}”. You are still the owner."
        event = "Declined"
    publish_notification(
        str(recipient["id"]),
        {
            "kind": KIND_ANSWERED,
            "artifact_id": artifact["id"],
            "transfer_id": transfer_id,
            "url": f"/artifacts/{artifact['id']}",
            "title": title,
            "body": row_body(event, person_name(answerer)),
            "event_key": f"ownership_transfer:{transfer_id}:answered",
            "target_type": TARGET_TYPE,
            "target_id": transfer_id,
        },
    )
    url = _absolute(f"/artifacts/{artifact['id']}")
    _deliver(
        recipient,
        f"{name} is now the owner of “{title}”" if accepted else f"{name} declined ownership of “{title}”",
        [sentence],
        "",
        url,
        _outcome_email(name, title, accepted, url),
    )


def notify_blocked(transfer_id: str) -> None:
    try:
        _notify_blocked(transfer_id)
    except Exception:
        logger.warning("ownership-offer: blocked notification failed for %s", transfer_id, exc_info=True)


def _notify_blocked(transfer_id: str) -> None:
    from app.notifications import publish_notification
    from src.artifacts.ownership_offers import resolve_offer_notice
    from src.repositories import artifact_ownership_transfers_repo, artifacts_repo

    row = artifact_ownership_transfers_repo().get(transfer_id)
    if row is None or row["status"] != "pending":
        return
    artifact = artifacts_repo().get(row["artifact_id"])
    if artifact is None:
        return
    publish_notification(
        str(row["from_user_id"]),
        {
            "kind": KIND_ANSWERED,
            "artifact_id": artifact["id"],
            "transfer_id": transfer_id,
            "url": f"/artifacts/{artifact['id']}",
            "title": _one_line(artifact.get("title") or "Untitled"),
            "body": row_body("Could not accept yet", "the live data audience"),
            "event_key": f"ownership_transfer:{transfer_id}:blocked",
            "target_type": TARGET_TYPE,
            "target_id": transfer_id,
        },
    )
    current = artifact_ownership_transfers_repo().get(transfer_id)
    if current is None or current["status"] != "pending":
        resolve_offer_notice(transfer_id, "No longer open", None)
