from __future__ import annotations

import logging
from typing import Any

from src.notification_wording import person_name, row_body

logger = logging.getLogger(__name__)

NO_ACCESS = "no_access"


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def _name_of(user: dict | None) -> str:
    return str((user or {}).get("name") or (user or {}).get("email") or "Someone")


def _content(mention: dict, thread: dict) -> tuple[str, str | None]:
    if mention["target_id"] == thread["id"]:
        return thread.get("body") or "", None
    from src.repositories import artifact_comments_repo

    reply = artifact_comments_repo().get_reply(mention["target_id"])
    return ((reply or {}).get("body") or ""), (reply or {}).get("id")


def _email(sender: str, title: str, excerpt_text: str, link: str | None) -> tuple[str, str, str]:
    from app.auth.email_templates import Quote, compose_email

    sender, title = _one_line(sender), _one_line(title)
    subject = f"{sender} mentioned you in “{title}”"
    text, body = compose_email(
        kind="Mention",
        preheader=_one_line(excerpt_text)[:140],
        heading=f"{sender} mentioned you in “{title}”",
        blocks=[Quote(sender, excerpt_text)],
        cta=("Open comment", link) if link else None,
        why="You're getting this because someone mentioned you in a comment.",
    )
    return subject, text, body


def _prepare(mention: dict) -> dict[str, Any] | None:
    from src.artifacts.mentions import excerpt, user_can_read_thread
    from src.artifacts.service import service
    from src.repositories import artifact_comments_repo, artifacts_repo, users_repo

    thread = artifact_comments_repo().get_thread(mention["thread_id"])
    artifact = artifacts_repo().get(thread["artifact_id"]) if thread else None
    recipient_id = mention["mentioned_user_id"]
    if (
        thread is None
        or artifact is None
        or not user_can_read_thread(recipient_id, artifact, author_user_id=thread.get("author_user_id"), thread=thread)
    ):
        return None
    sender_user = users_repo().get_by_id(mention["mentioned_by_user_id"]) if mention["mentioned_by_user_id"] else None
    title = artifact.get("title") or "Untitled"
    body_text, reply_id = _content(mention, thread)
    short = excerpt(body_text)
    link = service().comment_url(artifact, thread["id"], reply_id, page_id=thread.get("page_id"))
    return {
        "recipient_id": recipient_id,
        "sender": _name_of(sender_user),
        "title": title,
        "short": short,
        "link": link,
        "artifact_id": artifact["id"],
        "thread_id": thread["id"],
        "reply_id": reply_id,
        "payload": _hint(person_name(sender_user), title, short, link, artifact["id"], mention["id"]),
    }


def mention_hint(mention_id: str) -> dict[str, Any] | None:
    from src.repositories import artifact_comments_repo

    mention = artifact_comments_repo().get_mention(mention_id) if mention_id else None
    return _prepare(mention) if mention is not None else None


def run_mention_delivery(payload: dict) -> None:
    from app.auth._common import smtp_configured
    from app.notifications import publish_notification, record_in_inbox
    from app.worker.kinds_artifact_replies import mention_email_wanted
    from src.artifacts import share_notify
    from src.personal_agent.notices import mention_owned
    from src.repositories import artifact_comments_repo, users_repo

    mention_id = payload.get("mention_id")
    if not mention_id:
        raise RuntimeError("artifact-mention-deliver: payload missing mention_id")
    comments = artifact_comments_repo()
    mention = comments.get_mention(str(mention_id))
    if mention is None or mention.get("delivered_at") is not None:
        return
    prepared = _prepare(mention)
    if prepared is None:
        comments.mark_mention_delivered(mention["id"], error=NO_ACCESS)
        return

    recipient_id = prepared["recipient_id"]
    recipient = users_repo().get_by_id(recipient_id)
    hint = prepared["payload"]
    agent_owned = mention_owned(recipient_id, mention["id"])
    if agent_owned is None:
        raise RuntimeError(f"artifact-mention-deliver: notice of mention {mention['id']} unknown")
    if not agent_owned:
        record_in_inbox(recipient_id, hint)

    if (
        mention.get("email_sent_at") is None
        and smtp_configured()
        and (recipient or {}).get("email")
        and mention_email_wanted(recipient_id)
    ):
        subject, text, body = _email(prepared["sender"], prepared["title"], prepared["short"], prepared["link"])
        if not share_notify.send_user_email(recipient, subject, text, body):
            raise RuntimeError(f"artifact-mention-deliver: email to {recipient_id} failed")
        comments.mark_mention_email_sent(mention["id"])

    if not agent_owned:
        _publish_hint(publish_notification, recipient_id, hint)
    comments.mark_mention_delivered(mention["id"])
    _sweep_stale()


def _sweep_stale() -> None:
    from src.artifacts.service import MENTION_STALE_SECONDS, enqueue_mention_jobs
    from src.repositories import artifact_comments_repo

    try:
        stale = artifact_comments_repo().stale_pending_mention_ids(older_than_seconds=MENTION_STALE_SECONDS)
        enqueue_mention_jobs(stale)
    except Exception:
        logger.warning("artifact-mention-deliver: stale sweep failed", exc_info=True)


def _hint(sender: str, title: str, short: str, link: str | None, artifact_id: str, mention_id: str) -> dict:
    return {
        "kind": "artifact_mention",
        "title": _one_line(title) or "Untitled",
        "body": row_body("Mentioned you", sender),
        "excerpt": short,
        "url": link,
        "artifact_id": artifact_id,
        "event_key": f"mention:{mention_id}",
        "target_type": "artifact",
        "target_id": artifact_id,
    }


def _publish_hint(publish: Any, recipient_id: str, hint: dict) -> None:
    try:
        publish(recipient_id, hint)
    except Exception:
        logger.warning("artifact-mention-deliver: live hint to %s failed", recipient_id, exc_info=True)
