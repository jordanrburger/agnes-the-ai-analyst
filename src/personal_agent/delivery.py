from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from src.personal_agent.batches import day_start, live_reason
from src.personal_agent.owner_reads import deps_still_valid
from src.personal_agent.settings import setting

log = logging.getLogger(__name__)

DELIVER_JOB_KIND = "personal-agent-deliver"
DELIVER_BATCH_LIMIT = 100
INBOX_TITLE = "Your artifact agent"


def enqueue_pending(limit: int = DELIVER_BATCH_LIMIT) -> int:
    from src.repositories import jobs_repo, personal_agent_batches_repo

    ids = personal_agent_batches_repo().pending_outbox_ids(limit)
    for outbox_id in ids:
        jobs_repo().enqueue(
            DELIVER_JOB_KIND, {"outbox_id": outbox_id}, idempotency_key=f"{DELIVER_JOB_KIND}:{outbox_id}"
        )
    return len(ids)


def _skip_all(repo: Any, outbox_id: str) -> None:
    for destination in ("inbox", "slack", "telegram"):
        repo.set_destination(outbox_id, destination, "skipped")


def _inbox_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "personal_agent_message",
        "title": INBOX_TITLE,
        "body": row["text"],
        "event_key": f"personal_agent:{row['id']}",
        "url": row.get("url"),
    }


def _store_inbox(row: dict[str, Any]) -> bool:
    from app.notifications import inbox_envelope
    from src.repositories import notifications_inbox_repo

    envelope = inbox_envelope(_inbox_payload(row))
    if envelope is None:
        raise ValueError("inbox envelope rejected")
    return bool(notifications_inbox_repo().add(user_id=str(row["user_id"]), **envelope))


def _announce(row: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(str(row["user_id"]), _inbox_payload(row), inbox=False)
    except Exception:
        log.warning("personal agent: live notification failed", exc_info=True)


def _external(repo: Any, row: dict[str, Any], destination: str) -> None:
    from app.artifacts import watch_delivery
    from src.artifacts import watches

    outbox_id = str(row["id"])
    user_id = str(row["user_id"])
    if row["importance"] != "high":
        repo.set_destination(outbox_id, destination, "skipped")
        return
    linked = watches.slack_user_id(user_id) if destination == "slack" else watches.telegram_chat_id(user_id)
    if not linked:
        repo.set_destination(outbox_id, destination, "skipped")
        return
    if not repo.claim_destination(outbox_id, destination, "pending", "uncertain"):
        return
    text = str(row["text"]) + (f"\n{row['url']}" if row.get("url") else "")
    try:
        sender = watch_delivery.send_slack if destination == "slack" else watch_delivery.send_telegram
        confirmed = sender(user_id, text)
    except Exception:
        log.warning("personal agent: %s send unconfirmed", destination, exc_info=True)
        return
    if confirmed:
        repo.set_destination(outbox_id, destination, "sent")


def deliver(outbox_id: str) -> dict[str, Any]:
    from src.repositories import personal_agent_batches_repo

    repo = personal_agent_batches_repo()
    row = repo.get_outbox(outbox_id)
    if row is None or row["inbox_state"] != "pending":
        return {"skipped": "not_pending"}
    user_id = str(row["user_id"])
    reason = live_reason(user_id)
    if reason in ("paused", "account_inactive"):
        _skip_all(repo, outbox_id)
        return {"dropped": reason}
    if reason is not None:
        return {"deferred": reason}
    intent = repo.outbox_intent(outbox_id)
    if intent is None or not deps_still_valid(user_id, intent["deps"]):
        _skip_all(repo, outbox_id)
        return {"dropped": "access_changed"}
    if repo.messages_since(user_id, day_start(datetime.now(UTC))) >= int(setting("max_messages_per_day")):
        _skip_all(repo, outbox_id)
        return {"dropped": "daily_limit"}
    if not repo.claim_destination(outbox_id, "inbox", "pending", "uncertain"):
        return {"skipped": "claimed"}
    try:
        fresh = _store_inbox(row)
    except Exception:
        log.warning("personal agent: inbox write failed, will retry", exc_info=True)
        repo.set_destination(outbox_id, "inbox", "pending")
        return {"deferred": "inbox_unavailable"}
    repo.set_destination(outbox_id, "inbox", "sent")
    if fresh:
        _announce(row)
    for destination in ("slack", "telegram"):
        _external(repo, row, destination)
    return {"delivered": outbox_id}


def run_deliver_job(payload: dict) -> dict:
    return deliver(str(payload.get("outbox_id") or ""))
