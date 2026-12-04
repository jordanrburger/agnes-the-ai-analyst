from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from src.corporate_memory.question_routing import owners_on
from src.repositories.improvement_proposals_pg import PASSED_TO_OWNERS_KEY as PASSED_KEY

KIND = "memory_owner_digest"
TARGET_TYPE = "memory_owner_digest"
EVENT_PREFIX = "memory-owner-digest:"
DEFAULT_DAYS = 7
MIN_DAYS = 1
MAX_DAYS = 30
LINES_SHOWN = 3
REQUESTS_SCANNED = 1000
QUESTION = "question"
PROPOSAL = "proposal"
REQUEST = "decision_request"
REPLACED = "A newer digest replaced this"


@dataclass(frozen=True)
class Waiting:
    kind: str
    item_id: str
    title: str
    people: int
    since: datetime | None
    url: str
    passed_on: bool = False
    reason: str | None = None


def digest_days() -> int:
    from app.instance_config import get_value

    try:
        value = int(get_value("corporate_memory_v2", "owner_digest_days", default=DEFAULT_DAYS))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_DAYS
    return min(max(value, MIN_DAYS), MAX_DAYS)


def period(now: datetime, days: int) -> int:
    return now.astimezone(UTC).date().toordinal() // days


def event_key(index: int) -> str:
    return f"{EVENT_PREFIX}{index}"


def ordered(items: Iterable[Waiting]) -> list[Waiting]:
    far = datetime.max.replace(tzinfo=UTC)
    return sorted(items, key=lambda w: (not w.passed_on, -w.people, w.since or far, w.kind, w.item_id))


def _people(count: int) -> str:
    return "1 person" if count == 1 else f"{count} people"


def line(item: Waiting) -> str:
    parts = [item.title.strip()[:120], _people(item.people)]
    if item.since is not None:
        parts.append(f"since {item.since.astimezone(UTC).strftime('%-d %b')}")
    return ", ".join(parts)


def payload(items: Sequence[Waiting], index: int) -> dict[str, Any]:
    ranked = ordered(items)
    shown = "; ".join(line(item) for item in ranked[:LINES_SHOWN])
    more = len(ranked) - LINES_SHOWN
    body = f"{shown}; and {more} more" if more > 0 else shown
    count = len(ranked)
    return {
        "kind": KIND,
        "event_key": event_key(index),
        "title": f"{count} {'item waits' if count == 1 else 'items wait'} on you",
        "body": body[:1000],
        "url": ranked[0].url,
        "target_type": TARGET_TYPE,
        "target_id": str(index),
    }


def _question_items(only: str | None = None) -> dict[str, list[Waiting]]:
    from src.corporate_memory.open_questions import OpenQuestion, routed_open_groups
    from src.corporate_memory.question_asks import INBOX, meant_for_ids
    from src.repositories import memory_question_asks_repo, users_repo

    repo = memory_question_asks_repo()
    rows = repo.open_for_keys(repo.open_question_keys(channel=INBOX), channel=INBOX)
    if not rows:
        return {}
    groups = {wording.question_id: group for group in routed_open_groups() for wording in group.wordings}
    asked: dict[str, list[tuple[dict[str, Any], OpenQuestion]]] = {}
    for row in rows:
        group = groups.get(str(row["question_id"]))
        if group is not None and (only is None or str(row["user_id"]) == only):
            asked.setdefault(str(row["user_id"]), []).append((row, group))
    found: dict[str, list[Waiting]] = {}
    for user_id, pairs in asked.items():
        user = users_repo().get_by_id(user_id)
        if user is None:
            continue
        reachable = meant_for_ids(user, [group for _row, group in pairs])
        for row, group in pairs:
            if group.question_id not in reachable:
                continue
            found.setdefault(user_id, []).append(
                Waiting(
                    kind=QUESTION,
                    item_id=str(row["id"]),
                    title=group.subject,
                    people=group.distinct_users,
                    since=group.first_seen_at or row["asked_at"],
                    url=ask_path(user_id, str(row["id"])),
                )
            )
    return found


def ask_path(user_id: str, ask_id: str) -> str:
    from src.corporate_memory.question_inbox import KIND, TARGET_TYPE, inbox_path
    from src.repositories import notifications_inbox_repo

    found = notifications_inbox_repo().open_for_target(user_id, KIND, TARGET_TYPE, ask_id)
    return f"/inbox?tab=needs_you&item={quote(str(found[0]['id']), safe='')}" if found else inbox_path()


def proposal_path(proposal_id: str) -> str:
    return f"/admin/improvement/proposals/{quote(proposal_id, safe='')}"


def _proposal_title(proposal: Mapping[str, Any]) -> str:
    payload = proposal.get("payload") or {}
    return str(proposal.get("title") or payload.get("title") or proposal.get("subject") or proposal["id"])


def _proposal_item(proposal: Mapping[str, Any], *, passed_on: bool) -> Waiting:
    payload = proposal.get("payload") or {}
    marker = payload.get(PASSED_KEY) if passed_on else None
    return Waiting(
        kind=PROPOSAL,
        item_id=str(proposal["id"]),
        title=_proposal_title(proposal),
        people=int(proposal.get("support_distinct_users") or 0),
        since=proposal.get("created_at"),
        url=proposal_path(str(proposal["id"])),
        passed_on=passed_on,
        reason=str(marker.get("reason")) if isinstance(marker, Mapping) and marker.get("reason") else None,
    )


def _proposal_items(owners: Mapping[str, Sequence[str]], only: str | None = None) -> dict[str, list[Waiting]]:
    from src.corporate_memory.curator_queue import decidable_domains, open_memory_proposals
    from src.corporate_memory.owner_handoff import decision_owner_may_decide, passed
    from src.corporate_memory.who_decides import curated_domains_by_person

    proposals = open_memory_proposals(own_only=True)
    found: dict[str, list[Waiting]] = {}
    for user_id, curated in curated_domains_by_person().items():
        if only is not None and user_id != only:
            continue
        for proposal in proposals:
            if not passed(proposal) and decidable_domains(proposal, curated):
                found.setdefault(user_id, []).append(_proposal_item(proposal, passed_on=False))
    decided: dict[str, set[str]] = {}
    for domain_id, user_ids in owners.items():
        for user_id in user_ids:
            decided.setdefault(user_id, set()).add(domain_id)
    for user_id, domains in decided.items():
        for proposal in proposals:
            if decision_owner_may_decide(proposal, domains):
                found.setdefault(user_id, []).append(_proposal_item(proposal, passed_on=True))
    return found


def request_path(request_id: str) -> str:
    return f"/decisions/requests/{quote(request_id, safe='')}"


def open_requests() -> list[dict[str, Any]]:
    from src.repositories import decision_requests_repo
    from src.repositories.decision_requests_pg import OPEN

    return decision_requests_repo().list_for(
        scope="routed",
        user_id=None,
        owned_domain_ids=None,
        statuses=[OPEN],
        domain_id=None,
        q=None,
        limit=REQUESTS_SCANNED,
        offset=0,
    )


def _request_items(
    requests: Sequence[Mapping[str, Any]], owners: Mapping[str, Sequence[str]]
) -> dict[str, list[Waiting]]:
    from src.repositories import decision_requests_repo

    routed = [r for r in requests if r.get("domain_id")]
    if not routed:
        return {}
    votes = decision_requests_repo().vote_counts(str(r["id"]) for r in routed)
    found: dict[str, list[Waiting]] = {}
    for request in routed:
        request_id = str(request["id"])
        item = Waiting(
            kind=REQUEST,
            item_id=request_id,
            title=str(request["question"]),
            people=max(votes.get(request_id, 0), 1),
            since=request.get("requested_at"),
            url=request_path(request_id),
            passed_on=request.get("passed_at") is not None,
            reason=request.get("context") if request.get("passed_at") is not None else None,
        )
        for user_id in owners.get(str(request["domain_id"]), []):
            found.setdefault(user_id, []).append(item)
    return found


def _decisions_on() -> bool:
    from app.instance_config import get_company_decisions_enabled

    return bool(get_company_decisions_enabled())


def waiting_by_owner(only: str | None = None) -> dict[str, list[Waiting]]:
    from src.company_decisions.routing import owners_by_domain

    owners = {
        domain_id: [user_id for user_id in user_ids if only is None or user_id == only]
        for domain_id, user_ids in owners_by_domain().items()
    }
    requests = open_requests() if _decisions_on() else []
    merged: dict[str, list[Waiting]] = {}
    for part in (_question_items(only), _proposal_items(owners, only), _request_items(requests, owners)):
        for user_id, items in part.items():
            merged.setdefault(user_id, []).extend(items)
    return {user_id: ordered(items) for user_id, items in merged.items()}


def waiting_for(user_id: str) -> list[Waiting]:
    return waiting_by_owner(only=user_id).get(user_id, [])


def _active(user_id: str) -> bool:
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    return user is not None and user.get("active", True) is not False


def run_owner_digest(now: datetime | None = None) -> dict[str, Any]:
    from app.notifications import publish_notification, resolve_notifications

    if not owners_on():
        return {"status": "off", "owners": 0}
    now = now or datetime.now(UTC)
    index = period(now, digest_days())
    owners = 0
    for user_id, items in waiting_by_owner().items():
        if items and _active(user_id):
            publish_notification(user_id, payload(items, index))
            owners += 1
    resolve_notifications(event_key(index - 1), REPLACED)
    return {"status": "ok", "owners": owners, "period": index}
