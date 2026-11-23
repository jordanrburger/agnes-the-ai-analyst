"""Telling a new artifact grantee (spec §1 "Telling the person").

Called from :func:`app.api.sharing._after_share_commit`, once, after the
sharing PUT's transaction has committed. It notifies ``added ∪ raised``
only — a removal or a lowered level sends nothing. Before each send it
re-reads the grant and the recipient's active flag so a revoke that lands
before delivery is never announced. It never raises: every send is
independently wrapped, and a failure is logged, not propagated, so a
mail-relay or bot outage can never fail the share itself.

Content carries the artifact title, the sharer's name, the granted role and
the reader link (``reader_urls``) — never a password, data token, query
data, review finding or document content. Every untrusted value (title,
display name) is HTML-escaped in the email body; the chat text is sent
plain, as ``watch_delivery`` already does for its own messages.
"""

from __future__ import annotations

import logging

from src.artifacts.grants import GrantDiff
from src.notification_wording import person_name, row_body, thing_name

logger = logging.getLogger(__name__)


def _sharer_name(sharer: dict) -> str:
    return sharer.get("name") or sharer.get("email") or "Someone"


def _reader_url(artifact: dict) -> str | None:
    from src.artifacts.service import service

    try:
        urls = service().reader_urls(artifact)
        return urls.get("share_url") or urls.get("url")
    except Exception:
        logger.warning("share-notify: could not build a reader url for %s", artifact.get("id"), exc_info=True)
        return None


def _plain_text(sharer_name: str, title: str, role: str, url: str | None) -> str:
    line = f"{sharer_name} shared “{title}” with you as {role}."
    return f"{line}\n{url}" if url else line


def _email_subject(sharer_name: str, title: str) -> str:
    return f"{sharer_name} shared “{title}” with you"


_ROLE_PHRASES = {
    "Reader": "You can read it",
    "Commenter": "You can read and comment",
    "Editor": "You can edit it",
}


def _app_url(artifact: dict) -> str:
    from src.artifacts.access_request_notify import notify_base_url

    return f"{notify_base_url()}/artifacts/{artifact['id']}"


def _head_summary(artifact: dict) -> str | None:
    if artifact.get("summary"):
        return artifact["summary"]
    head = artifact.get("head_version")
    if not head:
        return None
    from src.repositories import artifacts_repo

    try:
        version = artifacts_repo().get_version(artifact["id"], int(head))
    except Exception:
        return None
    return (version or {}).get("summary")


def _as_recipient_sees(artifact: dict, user: dict) -> dict:
    from app.artifacts.access import effective_level
    from app.auth.elevation import admin_reach, run_unnarrowed
    from src.artifacts.code_review import as_seen_at

    def seen() -> dict:
        viewer = {**user, "is_admin": admin_reach(user)}
        return as_seen_at(artifact, effective_level(viewer, artifact))

    try:
        return run_unnarrowed(seen)
    except Exception:
        logger.warning("share-notify: could not resolve the version %s sees", user.get("id"), exc_info=True)
        return artifact


def _email_body(artifact: dict, sharer_name: str, title: str, role: str) -> tuple[str, str]:
    from app.auth.email_templates import Card, compose_email

    role_phrase = _ROLE_PHRASES.get(role, f"Your role is {role}")
    summary = " ".join(str(_head_summary(artifact) or "").split())
    return compose_email(
        kind="Shared with you",
        preheader=f"{role_phrase}.",
        heading=_email_subject(sharer_name, title),
        blocks=[
            Card(title=title, kind="Artifact", snippet=summary[:300], meta=f"{role_phrase} · Shared by {sharer_name}")
        ],
        cta=("Open artifact", _app_url(artifact)),
        why=f"You're getting this because {sharer_name} shared an artifact with you.",
    )


def send_user_email(user: dict, subject: str, text: str, html_body: str) -> bool:
    """One email to ``user`` through the instance's SMTP relay. ``False`` when
    the user has no address, SMTP isn't configured on this instance, or the
    send failed (logged). Never raises.

    "Not configured" is not "failed" — a caller that reports per-channel
    failure (the expiry reminders' ``last_error``) checks
    ``app.auth._common.smtp_configured()`` itself before deciding whether a
    ``False`` here counts against ``email``.

    Shared with the expiry reminders (``app.worker.kinds_artifact_expiry``):
    the transport is common, the recipient rules and copy are each caller's.
    ``html_body`` must already be escaped by the caller.
    """
    email = user.get("email")
    if not email:
        return False
    from app.auth._common import send_smtp_email, smtp_configured

    if not smtp_configured():
        return False
    try:
        send_smtp_email(email, subject, text, html_body)
    except Exception:
        logger.warning("artifact-notify: email failed for %s", user.get("id"), exc_info=True)
        return False
    return True


def _chat_linked(user_id: str) -> bool | None:
    """Whether the user has a Telegram or Slack link a message could reach;
    ``None`` when the links could not be read (unknown, not absent)."""
    from src.artifacts import watches as w

    try:
        telegram = w.telegram_chat_id(user_id) is not None and bool(w.telegram_token())
        slack = bool(w.slack_user_id(user_id)) and bool(w.slack_token())
    except Exception:
        logger.warning("artifact-notify: could not read chat links for %s", user_id, exc_info=True)
        return None
    return telegram or slack


def _send_google_chat(user_id: str, text: str) -> str:
    from src.google_chat.sender import send_dm

    try:
        return send_dm(user_id, text).status
    except Exception:
        logger.warning("artifact-notify: Google Chat delivery failed for %s", user_id, exc_info=True)
        return "failed"


def send_user_chat(user_id: str, text: str, *, unfurl: bool = True, slack_text: str | None = None) -> str:
    from app.artifacts.watch_delivery import send_slack, send_telegram

    for sender in (send_telegram, send_slack):
        try:
            if sender is send_slack:
                body = text if slack_text is None else slack_text
                sent = sender(user_id, body, unfurl=False) if not unfurl else sender(user_id, body)
            else:
                sent = sender(user_id, text)
            if sent:
                return "sent"
        except Exception:
            logger.warning("artifact-notify: chat delivery failed for %s", user_id, exc_info=True)
    google_chat = _send_google_chat(user_id, text)
    if google_chat == "sent":
        return "sent"
    # ``not_linked`` only for a CONFIRMED absence of links: when the lookup
    # itself fails we cannot tell, and a message that did not arrive is a
    # failure until proven otherwise.
    if google_chat != "not_linked":
        return "failed"
    return "not_linked" if _chat_linked(user_id) is False else "failed"


def _send_email(user: dict, *, artifact: dict, sharer_name: str, title: str, role: str) -> None:
    text, html_body = _email_body(_as_recipient_sees(artifact, user), sharer_name, title, role)
    send_user_email(user, _email_subject(sharer_name, title), text, html_body)


def _send_chat(user_id: str, text: str) -> None:
    send_user_chat(user_id, text)


def _prepare(user_id: str, level: str, *, artifact: dict, sharer: dict, url: str | None) -> dict | None:
    from app.artifacts.access import role_name
    from src.repositories import artifacts_repo, users_repo

    # Re-check: a revoke or downgrade that lands between commit and this
    # send must never be announced as still current.
    if artifacts_repo().user_level(artifact["id"], user_id) != level:
        return None
    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        return None

    role = role_name(level) or level
    title = artifact.get("title") or "Untitled"
    sharer_name = _sharer_name(sharer)
    return {
        "user": user,
        "role": role,
        "title": title,
        "sharer_name": sharer_name,
        "text": _plain_text(sharer_name, title, role, url),
        "payload": _payload(
            artifact,
            stamp=_grant_stamp(artifact["id"], user_id, level),
            title=thing_name(title, "Untitled"),
            body=row_body("Shared with you", person_name(sharer), role[:1].upper() + role[1:]),
            url=url,
        ),
    }


def share_notice(artifact_id: str, user_id: str, level: str, sharer_id: str | None) -> tuple[dict, str] | None:
    from src.repositories import artifacts_repo, users_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or artifact.get("status") == "trashed":
        return None
    current = artifacts_repo().user_level(artifact_id, user_id)
    if not current:
        return None
    sharer = (users_repo().get_by_id(sharer_id) if sharer_id else None) or {}
    prepared = _prepare(user_id, str(current), artifact=artifact, sharer=sharer, url=_reader_url(artifact))
    if prepared is None:
        return None
    return prepared["payload"], prepared["text"]


def _notify_one(
    user_id: str, level: str, *, artifact: dict, sharer: dict, url: str | None, agent_owned: bool = False
) -> None:
    prepared = _prepare(user_id, level, artifact=artifact, sharer=sharer, url=url)
    if prepared is None:
        return
    if not agent_owned:
        _publish(user_id, artifact, prepared["payload"])
    _send_email(
        prepared["user"],
        artifact=artifact,
        sharer_name=prepared["sharer_name"],
        title=prepared["title"],
        role=prepared["role"],
    )
    if not agent_owned:
        _send_chat(user_id, prepared["text"])


def _grant_stamp(artifact_id: str, user_id: str, level: str) -> str:
    from src.repositories import artifacts_repo

    for grant in artifacts_repo().user_grants_for(artifact_id):
        if grant.get("user_id") == user_id:
            assigned = grant.get("assigned_at")
            return f"{level}:{assigned.isoformat() if hasattr(assigned, 'isoformat') else assigned}"
    return level


def _payload(artifact: dict, *, stamp: str, title: str, body: str, url: str | None) -> dict:
    return {
        "kind": "artifact_share",
        "title": title,
        "body": body,
        "url": url or f"/artifacts/{artifact['id']}",
        "event_key": f"artifact_share:{artifact['id']}:{stamp}",
        "target_type": "artifact",
        "target_id": artifact["id"],
    }


def _publish(user_id: str, artifact: dict, payload: dict) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(user_id, payload)
    except Exception:
        logger.warning("share-notify: inbox notice failed for %s on %s", user_id, artifact.get("id"), exc_info=True)


def notify_new_grantees(artifact: dict, diff: GrantDiff | None, *, sharer: dict) -> None:
    """Tell every user in ``diff.added ∪ diff.raised`` they can now reach
    *artifact*. Never raises."""
    if diff is None:
        return
    targets = [*diff.added, *diff.raised]
    if not targets:
        return
    url = _reader_url(artifact)
    for user_id, level in targets:
        try:
            _notify_one(
                user_id, level, artifact=artifact, sharer=sharer, url=url, agent_owned=user_id in diff.agent_notices
            )
        except Exception:
            logger.warning("share-notify: failed for %s on artifact %s", user_id, artifact.get("id"), exc_info=True)
