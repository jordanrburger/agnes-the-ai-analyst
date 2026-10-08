from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

ADMIN_QUEUE_KIND = "admin_queue"
ADMIN_QUEUE_TARGET = "admin_queue"
ITEMS_PER_QUEUE_CAP = 500

_QUEUE_NOUNS: dict[str, tuple[str, str]] = {
    "store_submissions": ("store submission", "store submissions"),
    "store_verification": ("verification request", "verification requests"),
    "agent_share_requests": ("agent share request", "agent share requests"),
    "memory_items": ("Corporate Memory item", "Corporate Memory items"),
    "studio_suggestions": ("Studio suggestion", "Studio suggestions"),
    "issue_reports": ("issue report", "issue reports"),
}

_SUBMISSION_REASONS = {
    "blocked_inline": "failed the upload checks",
    "blocked_llm": "was blocked by review",
    "review_error": "could not be reviewed",
}


def queue_event_key(queue_key: str) -> str:
    return f"admin_queue:{queue_key}"


def item_event_key(queue_key: str, item_id: str) -> str:
    return f"admin_queue:{queue_key}:{item_id}"


def queue_title(count: int, blurb: str) -> str:
    return f"{count} {blurb}".rstrip(".")


def backlog_title(queue_key: str, count: int) -> str:
    one, many = _QUEUE_NOUNS[queue_key]
    return f"{count} {one} was already waiting" if count == 1 else f"{count} {many} were already waiting"


def _join(*parts: Any, sep: str = " · ") -> str | None:
    text = sep.join(str(p).strip() for p in parts if p is not None and str(p).strip())
    return text or None


def _submission_card(row: dict) -> dict:
    name = _join(row.get("name"), row.get("version"), sep=" ") or "A submission"
    submitter = row.get("submitter_email")
    reason = _SUBMISSION_REASONS.get(row.get("status"), "was blocked before publishing")
    return {
        "title": f"{name} {reason}",
        "body": _join(row.get("type"), f"submitted by {submitter}" if submitter else None),
        "url": f"/admin/store/submissions/{quote(str(row['id']), safe='')}",
    }


def _verification_card(row: dict) -> dict:
    label = row.get("title") or row.get("name") or "An item"
    owner = row.get("owner")
    return {
        "title": f"{label} asks to be verified",
        "body": _join(row.get("type"), f"by {owner}" if owner else None),
        "url": f"/marketplace/flea/{quote(str(row['id']), safe='')}?from=admin-moderation",
    }


def _share_card(row: dict) -> dict:
    requester = row.get("requester") or "Someone"
    resource = row.get("resource_name") or "an agent"
    group = row.get("group_name") or "a group"
    return {
        "title": f"{requester} wants to share {resource} with {group}",
        "body": row.get("note"),
        "url": f"/admin/store?share={quote(str(row['id']), safe='')}",
    }


def _memory_card(row: dict) -> dict:
    return {
        "title": f"New Corporate Memory item: {row.get('title') or 'untitled'}",
        "body": _join(row.get("category"), row.get("domain")),
        "url": f"/admin/corporate-memory#item-{quote(str(row['id']), safe='')}",
    }


def _humanize(slug: Any) -> str:
    return " ".join(str(slug or "").replace("-", " ").replace("_", " ").split())


def _studio_card(row: dict) -> dict:
    author = row.get("created_by")
    return {
        "title": f"Suggested {_humanize(row.get('domain')) or 'item'}: {row.get('payload_name') or 'untitled'}",
        "body": f"by {author}" if author else None,
        "url": f"/admin/studio/suggestions?suggestion={quote(str(row['id']), safe='')}",
    }


def _issue_card(row: dict) -> dict:
    reporter = row.get("created_by_email")
    return {
        "title": f"#{row['number']} {row.get('title') or 'Untitled report'}",
        "body": _join(row.get("kind"), f"reported by {reporter}" if reporter else None),
        "url": f"/admin/issues?report={row['number']}",
    }


_CARDS: dict[str, Callable[[dict], dict]] = {
    "store_submissions": _submission_card,
    "store_verification": _verification_card,
    "agent_share_requests": _share_card,
    "memory_items": _memory_card,
    "studio_suggestions": _studio_card,
    "issue_reports": _issue_card,
}


def _by(verb: str, actor: str | None) -> str:
    return f"{verb} by {actor}" if actor else verb


_OUTCOMES: dict[str, dict[str, Callable[[str | None], str]]] = {
    "store_submissions": {
        "approved": lambda actor: _by("Approved", actor),
        "overridden": lambda actor: _by("Overridden", actor),
        "deleted": lambda actor: "Deleted",
        "pending_inline": lambda actor: "Being checked again",
        "pending_llm": lambda actor: "Being reviewed again",
        "unpublished": lambda actor: "Unpublished",
    },
    "store_verification": {
        "verified": lambda actor: _by("Verified", actor),
        "changes_requested": lambda actor: _by("Changes requested", actor),
        "none": lambda actor: "Request withdrawn",
    },
    "agent_share_requests": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
    },
    "memory_items": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
        "revoked": lambda actor: "Revoked",
        "expired": lambda actor: "Expired",
    },
    "studio_suggestions": {
        "approved": lambda actor: _by("Approved", actor),
        "rejected": lambda actor: _by("Rejected", actor),
    },
    "issue_reports": {
        "resolved": lambda actor: _by("Resolved", actor),
    },
}


def outcome_text(queue_key: str, state: dict | None) -> str:
    if state is None:
        return "Deleted"
    if queue_key == "store_submissions" and state.get("state") == "approved" and state.get("model"):
        return "Approved by the automatic review"
    builder = _OUTCOMES.get(queue_key, {}).get(str(state.get("state")))
    return builder(state.get("actor")) if builder else "Handled"


def _decision_queue_keys() -> list[str]:
    from app.web.admin_signals import ZONE_NEEDS_YOU, signals_for_zone

    return [spec.key for spec in signals_for_zone(ZONE_NEEDS_YOU) if spec.severity == "action"]


def _silenced(queue_key: str) -> bool:
    if queue_key != "memory_items":
        return False
    from app.instance_config import get_value

    return not get_value("corporate_memory", "notify_on_new_items", default=True)


def _announce_backlog(inbox: Any, recipient_ids: list[str], resolved: Any, backlog: int, *, rearm: bool) -> None:
    from app.notifications import inbox_envelope, publish_notification

    payload = {
        "kind": ADMIN_QUEUE_KIND,
        "title": backlog_title(resolved.key, backlog),
        "url": resolved.signal.href,
        "event_key": queue_event_key(resolved.key),
        "target_type": ADMIN_QUEUE_TARGET,
        "target_id": resolved.key,
    }
    envelope = inbox_envelope(payload)
    if envelope is None:
        return
    for user_id in recipient_ids:
        inserted = inbox.upsert_rolling(user_id=user_id, rearm=rearm, **envelope)
        if inserted or rearm:
            publish_notification(user_id, {**payload, **envelope}, inbox=False)


def _item_payload(queue_key: str, row: dict) -> dict:
    card = _CARDS[queue_key](row)
    return {
        "kind": ADMIN_QUEUE_KIND,
        "title": card["title"],
        "body": card["body"],
        "url": card["url"],
        "event_key": item_event_key(queue_key, str(row["id"])),
        "target_type": queue_key,
        "target_id": str(row["id"]),
    }


def _announce_item(inbox: Any, queue_key: str, row: dict, user_ids: list[str]) -> None:
    from app.notifications import inbox_envelope, publish_notification

    payload = _item_payload(queue_key, row)
    envelope = inbox_envelope(payload)
    if envelope is None:
        return
    for user_id in user_ids:
        inbox.upsert_rolling(user_id=user_id, rearm=True, **envelope)
        publish_notification(user_id, {**payload, **envelope}, inbox=False)


def _refresh_item_text(inbox: Any, queue_key: str, row: dict, stored: tuple, mixed: bool) -> None:
    from app.notifications import inbox_envelope

    envelope = inbox_envelope(_item_payload(queue_key, row))
    if envelope is None:
        return
    fresh = (envelope["title"], envelope["body"], envelope["url"])
    if fresh != stored or mixed:
        inbox.update_open_text(
            ADMIN_QUEUE_KIND,
            queue_key,
            str(row["id"]),
            title=envelope["title"],
            body=envelope["body"],
            url=envelope["url"],
        )


def _sync_items(
    inbox: Any,
    items: Any,
    queue_key: str,
    cutoff: Any,
    recipient_ids: list[str],
    open_rows: list[dict],
    *,
    announce: bool = True,
) -> None:
    recipients = set(recipient_ids)
    open_by_item: dict[str, set[str]] = {}
    stored_text: dict[str, tuple[Any, Any, Any]] = {}
    stale: dict[str, bool] = {}
    for stored in open_rows:
        item_id = str(stored["target_id"])
        open_by_item.setdefault(item_id, set()).add(str(stored["user_id"]))
        stored_text.setdefault(item_id, (stored["title"], stored["body"], stored["url"]))
        if stored_text[item_id] != (stored["title"], stored["body"], stored["url"]):
            stale[item_id] = True

    current = items.waiting_since(queue_key, cutoff, limit=ITEMS_PER_QUEUE_CAP) if announce else []
    for row in current:
        known = open_by_item.get(str(row["id"]), set())
        missing = [user_id for user_id in recipient_ids if user_id not in known]
        if missing:
            _announce_item(inbox, queue_key, row, missing)
        if known:
            _refresh_item_text(inbox, queue_key, row, stored_text[str(row["id"])], stale.get(str(row["id"]), False))

    current_ids = {str(row["id"]) for row in current}
    candidates = sorted(set(open_by_item) - current_ids)
    states = items.states(queue_key, candidates)
    for item_id in candidates:
        state = states.get(item_id)
        if state is not None and state.get("waiting"):
            continue
        inbox.resolve_target(ADMIN_QUEUE_KIND, queue_key, item_id, outcome_text(queue_key, state))

    if any(str(stored["user_id"]) not in recipients for stored in open_rows):
        inbox.resolve_target_except_users(ADMIN_QUEUE_KIND, queue_key, recipient_ids, "You are no longer an admin")


def run_admin_queue_notifications(payload: dict | None = None) -> dict[str, Any]:
    from app.notifications import admin_recipients
    from app.services.admin_dashboard import resolve_waiting_decisions
    from src.repositories import (
        admin_queue_items_repo,
        admin_queue_notification_state_repo,
        notifications_inbox_repo,
        use_pg,
    )

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    inbox = notifications_inbox_repo()
    state = admin_queue_notification_state_repo()
    items = admin_queue_items_repo()
    previous = state.counts()
    cutoffs = state.cutoffs()
    recipient_ids = [r["id"] for r in admin_recipients()]
    waiting = {r.key: r for r in resolve_waiting_decisions()}
    report: dict[str, Any] = {}
    for queue_key in _decision_queue_keys():
        resolved = waiting.get(queue_key)
        if resolved is not None and resolved.failed:
            report[queue_key] = "unchecked"
            continue
        silenced = _silenced(queue_key)
        count = 0 if resolved is None or silenced else resolved.count
        last = previous.get(queue_key, 0)
        event_key = queue_event_key(queue_key)
        try:
            cutoff = cutoffs.get(queue_key) or state.ensure_cutoff(queue_key)
            if count <= 0:
                resolution = "Turned off" if silenced else "Queue cleared"
                inbox.resolve(event_key, resolution)
                if not silenced:
                    _sync_items(
                        inbox,
                        items,
                        queue_key,
                        cutoff,
                        recipient_ids,
                        inbox.open_target_rows(ADMIN_QUEUE_KIND, queue_key),
                        announce=False,
                    )
                inbox.resolve_target(ADMIN_QUEUE_KIND, queue_key, None, resolution)
                baseline = 0
            else:
                backlog = items.waiting_before(queue_key, cutoff)
                if backlog <= 0:
                    inbox.resolve(event_key, "Queue cleared")
                    baseline = 0
                else:
                    _announce_backlog(inbox, recipient_ids, resolved, backlog, rearm=backlog > last)
                    inbox.resolve_except(event_key, recipient_ids, "You are no longer an admin")
                    baseline = max(backlog, last)
                _sync_items(
                    inbox,
                    items,
                    queue_key,
                    cutoff,
                    recipient_ids,
                    inbox.open_target_rows(ADMIN_QUEUE_KIND, queue_key),
                )
            if baseline != last or queue_key not in previous:
                state.set_count(queue_key, baseline)
        except Exception:
            logger.exception("admin-queue-notifications: queue %s could not be updated", queue_key)
            report[queue_key] = "failed"
            continue
        report[queue_key] = count
    return {"status": "ok", "recipients": len(recipient_ids), "queues": report}
