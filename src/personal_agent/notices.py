from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy.engine import Connection

from src.personal_agent import conversation

log = logging.getLogger(__name__)

FALLBACK_DELAY_SECONDS = 300
FALLBACK_LIMIT = 100
NOTICE_KINDS = frozenset({"mention", "share"})


def agent_active(user_id: str) -> bool:
    from src.personal_agent import spend
    from src.personal_agent.batches import live_reason

    return live_reason(user_id) is None and spend.admits(user_id)


def open_notice(
    conn: Connection,
    *,
    user_id: str | None,
    event_id: str | None,
    kind: str,
    artifact_id: str,
    actor_user_id: str | None,
    mention_id: str | None = None,
    level: str | None = None,
) -> bool:
    if not user_id or not event_id or kind not in NOTICE_KINDS or str(user_id) == str(actor_user_id or ""):
        return False
    try:
        if not agent_active(str(user_id)):
            return False
        from src.repositories import personal_agent_notices_repo

        with conn.begin_nested():
            return bool(
                personal_agent_notices_repo().open_on(
                    conn,
                    user_id=str(user_id),
                    event_id=str(event_id),
                    kind=kind,
                    artifact_id=str(artifact_id),
                    delay_seconds=FALLBACK_DELAY_SECONDS,
                    mention_id=mention_id,
                    level=level,
                    actor_user_id=actor_user_id,
                )
            )
    except Exception:
        log.warning("personal agent: could not record a notice, the standard notification stays", exc_info=True)
        return False


def mention_owned(user_id: str, mention_id: str) -> bool | None:
    try:
        from src.repositories import personal_agent_notices_repo

        return bool(personal_agent_notices_repo().exists_for_mention(str(user_id), str(mention_id)))
    except Exception:
        log.warning("personal agent: could not read the notice of a mention", exc_info=True)
        return None


def agent_events(user_id: str, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.repositories import personal_agent_notices_repo

    recipient = [str(event["event_id"]) for event in events if event.get("audience") == "recipient"]
    owned = personal_agent_notices_repo().open_event_ids(user_id, recipient) if recipient else set()
    return [event for event in events if event.get("audience") != "recipient" or str(event["event_id"]) in owned]


def hasten_on(conn: Connection, user_id: str, positions: Iterable[int], now: datetime) -> int:
    from src.repositories import personal_agent_notices_repo

    return int(personal_agent_notices_repo().hasten_on(conn, user_id, positions, now))


def claim_for_message(conn: Connection, user_id: str, event_ids: Iterable[str]) -> bool:
    from src.repositories import personal_agent_notices_repo

    repo = personal_agent_notices_repo()
    covered = {str(event_id) for event_id in event_ids}
    states = repo.lock_states_on(conn, user_id, covered)
    recipient = repo.recipient_event_ids_on(conn, user_id, covered)
    pending = {e for e in covered if states.get(e) == "open" or (e not in recipient and e not in states)}
    if covered and not pending:
        return False
    repo.claim_events_on(conn, user_id, states, "agent")
    return True


def _render(row: dict[str, Any]) -> tuple[dict[str, Any], str | None] | None:
    if row["kind"] == "mention":
        from app.worker.kinds_artifact_mentions import mention_hint

        hint = mention_hint(str(row["mention_id"] or ""))
        if hint is None or hint.get("recipient_id") != str(row["user_id"]):
            return None
        return hint["payload"], None
    from src.artifacts.share_notify import share_notice

    return share_notice(str(row["artifact_id"]), str(row["user_id"]), str(row["level"] or ""), row["actor_user_id"])


def _owner_can_read(user_id: str, dep: dict[str, Any]) -> bool:
    from src.personal_agent.owner_reads import deps_readable_by
    from src.repositories import users_repo

    person = users_repo().get_by_id(user_id)
    return person is not None and deps_readable_by({**person, "is_admin": False}, [dep])


def _share_content(row: dict[str, Any]) -> str | None:
    from app.artifacts.access import role_name
    from src.artifacts.feed import artifact_url
    from src.artifacts.service import service
    from src.personal_agent import messages
    from src.repositories import artifacts_repo, users_repo

    user_id = str(row["user_id"])
    artifact_id = str(row["artifact_id"])
    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or not _owner_can_read(user_id, {"artifact_id": artifact_id}):
        return None
    sharer = (users_repo().get_by_id(str(row["actor_user_id"])) if row["actor_user_id"] else None) or {}
    level = str(row["level"] or "")
    summary = service().head_summary(artifact)["head_summary"]
    return messages.share_message(
        str(sharer.get("name") or sharer.get("email") or "Someone"),
        artifact.get("title"),
        artifact_url(artifact),
        role_name(level) or level,
        summary,
    )


def _mention_content(row: dict[str, Any]) -> str | None:
    from app.worker.kinds_artifact_mentions import mention_hint
    from src.artifacts.feed import artifact_url
    from src.personal_agent import messages
    from src.repositories import artifacts_repo

    user_id = str(row["user_id"])
    hint = mention_hint(str(row["mention_id"] or ""))
    artifact_id = str((hint or {}).get("artifact_id") or "")
    artifact = artifacts_repo().get(artifact_id) if artifact_id else None
    if hint is None or artifact is None or not _owner_can_read(user_id, {"artifact_id": artifact_id}):
        return None
    thread_id = str(hint["thread_id"])
    reply_id = hint.get("reply_id")
    full = {"artifact_id": artifact_id, "thread_ids": [thread_id], "reply_ids": [str(reply_id)] if reply_id else []}
    if _owner_can_read(user_id, full):
        return messages.mention_message(hint["sender"], artifact.get("title"), hint["link"], hint["short"])
    return messages.mention_message(hint["sender"], artifact.get("title"), artifact_url(artifact), "")


def conversation_content(row: dict[str, Any]) -> str | None:
    return _mention_content(row) if row["kind"] == "mention" else _share_content(row)


def deliver_fallback(row: dict[str, Any]) -> str:
    from app.notifications import inbox_envelope, publish_notification
    from src.artifacts.share_notify import send_user_chat
    from src.repositories import notifications_inbox_repo, personal_agent_notices_repo

    repo = personal_agent_notices_repo()
    user_id = str(row["user_id"])
    rendered = _render(row)
    if rendered is None:
        with repo.engine.begin() as conn:
            repo.claim_on(conn, str(row["id"]), "cancelled")
        return "cancelled"
    payload, chat_text = rendered
    session_id = conversation.resolve_main(user_id) if conversation.enabled() else None
    if session_id is not None:
        return _fallback_into_conversation(repo, row, payload, chat_text, session_id)
    envelope = inbox_envelope(payload)
    if envelope is None:
        raise ValueError("fallback notice rejected by the inbox")
    with repo.engine.begin() as conn:
        if not repo.claim_on(conn, str(row["id"]), "fallback"):
            return "claimed"
        fresh = notifications_inbox_repo().add_on(conn, user_id=user_id, **envelope)
    if fresh:
        try:
            publish_notification(user_id, payload, inbox=False)
        except Exception:
            log.warning("personal agent: live fallback notice failed", exc_info=True)
        if chat_text:
            send_user_chat(user_id, chat_text)
    return "fallback"


def _fallback_into_conversation(
    repo: Any, row: dict[str, Any], payload: dict[str, Any], chat_text: str | None, session_id: str
) -> str:
    from app.notifications import inbox_envelope, publish_notification
    from src.artifacts.share_notify import send_user_chat
    from src.personal_agent.delivery import neutralize_foreign_links, own_hosts

    user_id = str(row["user_id"])
    envelope = inbox_envelope(payload)
    if envelope is None:
        raise ValueError("fallback notice rejected by the inbox")
    composed = conversation_content(row)
    if composed is None:
        with repo.engine.begin() as conn:
            repo.claim_on(conn, str(row["id"]), "cancelled")
        return "cancelled"
    content = neutralize_foreign_links(composed, own_hosts())
    with repo.engine.begin() as conn:
        if not repo.claim_on(conn, str(row["id"]), "fallback"):
            return "claimed"
        posted = conversation.post(conn, session_id, conversation.NOTICE_POST_KEY.format(row["id"]), content)
    if posted.created:
        try:
            publish_notification(user_id, {**payload, "url": conversation.link(session_id)}, inbox=False)
        except Exception:
            log.warning("personal agent: live fallback notice failed", exc_info=True)
        if chat_text:
            send_user_chat(user_id, chat_text)
    return "fallback"


def run_fallback(now: datetime, limit: int = FALLBACK_LIMIT) -> int:
    from src.repositories import personal_agent_notices_repo

    delivered = 0
    for row in personal_agent_notices_repo().due(now, limit):
        try:
            delivered += deliver_fallback(row) == "fallback"
        except Exception:
            log.warning("personal agent: fallback notice failed", exc_info=True)
    return delivered
