from __future__ import annotations

import html
import logging

logger = logging.getLogger(__name__)

REPLY_JOB_KIND = "artifact-reply-deliver"
REPLY_JOB_ATTEMPTS = 5


def emails_enabled() -> bool:
    from app.switches import switch_value
    from src.repositories import RequiresPostgresBackend, user_preferences_repo

    if not switch_value("artifact_comment_emails"):
        return False
    try:
        user_preferences_repo()
    except RequiresPostgresBackend:
        return False
    return True


def email_choice(user_id: str) -> str:
    from src.repositories import user_preferences_repo

    return str(user_preferences_repo().get_artifact_comment_emails(user_id))


def mention_email_wanted(user_id: str) -> bool:
    return not emails_enabled() or email_choice(user_id) != "none"


def reply_recipients(thread: dict, reply_author_id: str | None, mentioned_ids: list[str]) -> list[str]:
    authors = [thread.get("author_user_id"), *[r.get("author_user_id") for r in thread.get("replies") or []]]
    skip = {reply_author_id, *mentioned_ids}
    recipients: list[str] = []
    for user_id in authors:
        if user_id and user_id not in skip and user_id not in recipients:
            recipients.append(user_id)
    return recipients


def enqueue_reply_jobs(reply_id: str, recipient_ids: list[str]) -> None:
    from src.repositories import jobs_repo

    for user_id in recipient_ids:
        for attempt in range(3):
            try:
                jobs_repo().enqueue(
                    REPLY_JOB_KIND,
                    {"reply_id": reply_id, "user_id": user_id},
                    max_attempts=REPLY_JOB_ATTEMPTS,
                    idempotency_key=f"artifact-reply:{reply_id}:{user_id}",
                )
                break
            except Exception:
                if attempt == 2:
                    logger.warning(
                        "artifacts: could not enqueue reply email %s for %s", reply_id, user_id, exc_info=True
                    )


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def _email(sender: str, title: str, excerpt_text: str, link: str | None) -> tuple[str, str, str]:
    subject = f"{_one_line(sender)} replied in “{_one_line(title)}”"
    text = f"{sender} replied in a comment thread you are part of on “{title}”:\n\n“{excerpt_text}”"
    body = (
        f"<p>{html.escape(sender)} replied in a comment thread you are part of on “{html.escape(title)}”:</p>"
        f"<blockquote>{html.escape(excerpt_text)}</blockquote>"
    )
    if link:
        text += f"\n\n{link}"
        body += f'<p><a href="{html.escape(link)}">Open the reply</a></p>'
    footer = "You can choose which artifact comments email you on your profile, under Notifications."
    text += f"\n\n{footer}"
    body += f"<p>{html.escape(footer)}</p>"
    return subject, text, body


def _sender_name(reply: dict) -> str:
    from src.artifacts.guests import guest_labels
    from src.repositories import users_repo

    if reply.get("author_user_id"):
        sender = users_repo().get_by_id(reply["author_user_id"]) or {}
        return str(sender.get("name") or sender.get("email") or "Someone")
    guest_id = reply.get("author_guest_id")
    if guest_id:
        return guest_labels([guest_id]).get(str(guest_id), "A guest")
    return "Someone"


def run_reply_delivery(payload: dict) -> None:
    from app.auth._common import smtp_configured
    from src.artifacts import share_notify
    from src.artifacts.mentions import excerpt, user_can_read_thread
    from src.artifacts.service import service
    from src.repositories import artifact_comments_repo, artifacts_repo, users_repo

    reply_id, recipient_id = payload.get("reply_id"), payload.get("user_id")
    if not reply_id or not recipient_id:
        raise RuntimeError("artifact-reply-deliver: payload missing reply_id or user_id")
    if not emails_enabled() or not smtp_configured():
        return
    comments = artifact_comments_repo()
    reply = comments.get_reply(str(reply_id))
    thread = comments.get_thread(reply["thread_id"]) if reply else None
    artifact = artifacts_repo().get(thread["artifact_id"]) if thread else None
    if (
        reply is None
        or thread is None
        or thread.get("status") == "dismissed"
        or artifact is None
        or artifact.get("status") == "trashed"
    ):
        return
    if recipient_id == reply.get("author_user_id") or email_choice(str(recipient_id)) != "all":
        return
    if not user_can_read_thread(
        str(recipient_id), artifact, author_user_id=thread.get("author_user_id"), thread=thread
    ):
        return
    recipient = users_repo().get_by_id(str(recipient_id))
    if not (recipient or {}).get("email"):
        return
    subject, text, body = _email(
        _sender_name(reply),
        artifact.get("title") or "Untitled",
        excerpt(reply.get("body") or ""),
        service().comment_url(artifact, thread["id"], reply["id"], page_id=thread.get("page_id")),
    )
    if not share_notify.send_user_email(recipient, subject, text, body):
        raise RuntimeError(f"artifact-reply-deliver: email to {recipient_id} failed")
