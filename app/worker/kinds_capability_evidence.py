from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

ASKS_PER_RECEIVER_PER_RUN = 2
ASK_SAME_HOLDER_DAYS = 30
HOLDERS_PER_RUN = 500
_INBOX_WINDOW = 200
RUN_PERIOD_SECONDS = 6 * 3600


def _rotated(items: list[tuple[str, str]], now: datetime) -> list[tuple[str, str]]:
    if len(items) <= HOLDERS_PER_RUN:
        return items
    start = (int(now.timestamp()) // RUN_PERIOD_SECONDS * HOLDERS_PER_RUN) % len(items)
    return (items[start:] + items[:start])[:HOLDERS_PER_RUN]


def _holder_name(holder: dict[str, Any]) -> str:
    if holder.get("kind") == "agent":
        return str((holder.get("agent") or {}).get("name") or "An agent")
    person = holder.get("person") or {}
    return str(person.get("name") or person.get("email") or "Someone")


def _people_url(holder: dict[str, Any]) -> str:
    email = str((holder.get("accountable") or {}).get("email") or "")
    return f"/people/{quote(email, safe='')}"


class _Asker:
    def __init__(self, now: datetime) -> None:
        from src.repositories import notifications_inbox_repo

        self.now = now
        self.inbox = notifications_inbox_repo()
        self.budget: dict[str, int] = {}
        self.recent: dict[str, set[str]] = {}
        self.keys_by_holder: dict[tuple[str, str], set[str]] = {}
        self.asked = 0

    def _left(self, receiver: str) -> int:
        if receiver not in self.budget:
            used = self.inbox.count_since(receiver, "capability_evidence", self.now - timedelta(days=1))
            self.budget[receiver] = ASKS_PER_RECEIVER_PER_RUN - used
        return self.budget[receiver]

    def _recent_keys(self, receiver: str) -> set[str]:
        if receiver not in self.recent:
            since = self.now - timedelta(days=ASK_SAME_HOLDER_DAYS)
            rows = self.inbox.list_for_user(receiver, limit=_INBOX_WINDOW)
            self.recent[receiver] = {
                str(r["target_id"])
                for r in rows
                if r.get("kind") == "capability_evidence" and r.get("target_id") and _aware(r["created_at"]) >= since
            }
        return self.recent[receiver]

    def ask_holder(self, holder_kind: str, holder_id: str, since: datetime) -> None:
        from app.notifications import publish_notification
        from src.people.capabilities import holder_ref
        from src.people.evidence import derive_for_holder, summary
        from src.repositories import capability_evidence_repo

        items = derive_for_holder(holder_kind, holder_id, since=since)
        if not items:
            return
        keys = {i["evidence_key"] for i in items}
        self.keys_by_holder[(holder_kind, holder_id)] = keys
        answered = capability_evidence_repo().answered_keys(keys)
        newest: dict[str, Any] = {}
        for item in items:
            if item["evidence_key"] in answered:
                continue
            current = newest.get(item["receiver_user_id"])
            if current is None or item["occurred_at"] > current["occurred_at"]:
                newest[item["receiver_user_id"]] = item
        if not newest:
            return
        holder = holder_ref(holder_kind, holder_id)
        if holder is None:
            return
        name = _holder_name(holder)
        for receiver, item in sorted(newest.items()):
            if self._left(receiver) <= 0 or self._recent_keys(receiver) & keys:
                continue
            key = item["evidence_key"]
            publish_notification(
                receiver,
                {
                    "kind": "capability_evidence",
                    "title": f"Did {name} help you?",
                    "body": summary(item["kind"], name)
                    + " Say so and it counts on their card; nobody else sees which piece of work it was.",
                    "event_key": f"capability_evidence:{key}",
                    "url": _people_url(holder),
                    "target_type": "capability_evidence",
                    "target_id": key,
                },
            )
            capability_evidence_repo().record_ask(dict(item))
            self.budget[receiver] = self._left(receiver) - 1
            self._recent_keys(receiver).add(key)
            self.asked += 1


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _topic_names(topic_ids: set[str]) -> dict[str, str]:
    from src.repositories import session_taxonomy_repo

    if not topic_ids:
        return {}
    return {
        n["id"]: str(n.get("name") or "") for n in session_taxonomy_repo().nodes(level="topic") if n["id"] in topic_ids
    }


def _confirmed_by_topic(holder_kind: str, holder_id: str, since: datetime) -> dict[str, set[str]]:
    from src.people.evidence import confirmed_help, topics_for
    from src.repositories import capability_evidence_repo

    receivers: dict[str, set[str]] = {}
    for row in capability_evidence_repo().confirmed_for_holder(holder_kind, holder_id, since):
        if row.get("capability_id") is None and row.get("topic_id"):
            receivers.setdefault(str(row["topic_id"]), set()).add(str(row["receiver_user_id"]))
    help_items = confirmed_help(holder_kind, holder_id, since, unlinked=True) if holder_kind == "person" else []
    topics = topics_for(help_items)
    for item in help_items:
        topic = topics.get(item["evidence_key"])
        if topic:
            receivers.setdefault(topic, set()).add(item["receiver_user_id"])
    return receivers


def _propose_for(holder_kind: str, holder_id: str, since: datetime, propose_after: int) -> int:
    from app.notifications import publish_notification
    from src.people.capabilities import MAX_ACTIVE, holder_ref
    from src.repositories import capabilities_repo
    from src.repository_errors import CapabilityNameTaken

    by_topic = _confirmed_by_topic(holder_kind, holder_id, since)
    ready = {t: len(r) for t, r in by_topic.items() if len(r) >= propose_after}
    if not ready:
        return 0
    repo = capabilities_repo()
    states = ("proposed", "declared", "confirmed", "stale", "dismissed")
    existing = repo.for_holders([(holder_kind, holder_id)], states).get((holder_kind, holder_id), [])
    names = _topic_names(set(ready))
    holder = holder_ref(holder_kind, holder_id)
    if holder is None:
        return 0
    proposed = 0
    room = MAX_ACTIVE - repo.count_active(holder_kind, holder_id)
    for topic, count in sorted(ready.items()):
        if proposed >= room:
            break
        on_topic = [r for r in existing if r.get("topic_id") == topic]
        if any(r["state"] != "dismissed" for r in on_topic):
            continue
        if any(int(r.get("proposal_evidence_count") or 0) * 2 > count for r in on_topic):
            continue
        name = " ".join(names.get(topic, "").split())[:80].strip()
        if not name:
            continue
        try:
            created = repo.create(
                {
                    "holder_kind": holder_kind,
                    "holder_id": holder_id,
                    "name": name,
                    "topic_id": topic,
                    "state": "proposed",
                    "proposal_evidence_count": count,
                    "created_by_user_id": None,
                }
            )
        except CapabilityNameTaken:
            continue
        accountable = holder.get("accountable") or {}
        if accountable.get("user_id"):
            publish_notification(
                str(accountable["user_id"]),
                {
                    "kind": "capability_proposal",
                    "title": f"People confirmed that {_holder_name(holder)} helped them with {name}",
                    "body": "Add it as a Capability, rename it, or dismiss it.",
                    "event_key": f"capability_proposal:{created['id']}",
                    "url": _people_url(holder),
                    "target_type": "capability",
                    "target_id": created["id"],
                },
            )
        proposed += 1
    return proposed


def run_capability_evidence(payload: dict) -> dict:
    from src.people.capabilities import LOOKBACK_DAYS, recompute, settings
    from src.people.switch import capabilities_enabled
    from src.repositories import (
        capabilities_repo,
        capability_evidence_repo,
        help_records_repo,
        use_pg,
    )

    if not use_pg() or not capabilities_enabled():
        return {"skipped": "capabilities_disabled"}
    now = datetime.now(UTC)
    since = now - timedelta(days=LOOKBACK_DAYS)
    config = settings()
    capabilities = capabilities_repo()

    asker = _Asker(now)
    for holder_kind, holder_id in _rotated(capabilities.holders_with_holder_confirmation(), now):
        try:
            asker.ask_holder(holder_kind, holder_id, since)
        except Exception:
            logger.warning("capability evidence: could not ask about %s %s", holder_kind, holder_id, exc_info=True)

    candidates = _rotated(
        sorted(
            set(capability_evidence_repo().unlinked_confirmed_holders(since))
            | set(help_records_repo().unlinked_confirmed_holders(since))
        ),
        now,
    )
    proposed = 0
    for holder_kind, holder_id in candidates:
        try:
            proposed += _propose_for(holder_kind, holder_id, since, config["propose_after"])
        except Exception:
            logger.warning("capability evidence: could not propose for %s %s", holder_kind, holder_id, exc_info=True)

    stale = retired = 0
    for row in capabilities.active_rows():
        updated = recompute(row["id"])
        if updated is None or updated.get("state") == row["state"]:
            continue
        if updated["state"] == "stale":
            stale += 1
        elif updated["state"] == "retired":
            retired += 1
    result = {"asked": asker.asked, "proposed": proposed, "stale": stale, "retired": retired}
    logger.info("capability evidence: %s", result)
    return result
