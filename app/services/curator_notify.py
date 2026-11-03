from __future__ import annotations

import logging
from typing import Any

from src.corporate_memory.curator_queue import DomainTally, review_url

logger = logging.getLogger(__name__)

KIND = "memory_curator"
ROLE_KIND = "memory_curator_role"
TARGET_TYPE = "memory_domain"
SWITCHED_OFF = "Curator review items are off"
NOTHING_LEFT = "Nothing left"
NOT_YOURS = "You no longer curate this domain"


def event_key(domain_id: str) -> str:
    return f"{KIND}:{domain_id}"


def role_event_key(domain_id: str, group_id: str) -> str:
    return f"{ROLE_KIND}:{domain_id}:{group_id}"


KNOWLEDGE_REVIEW_URL = "/knowledge/memory"


def _in_knowledge(user_id: str) -> bool:
    from app.instance_config import get_knowledge_enabled

    if not get_knowledge_enabled():
        return False
    from src.corporate_memory.curation import metric_owner_scope
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    return user is not None and not metric_owner_scope(user)


def _payload(
    domain_id: str,
    name: str,
    tally: DomainTally,
    in_knowledge: bool = False,
    only: str | None = None,
) -> dict[str, Any]:
    title = f"{name} memory review"
    if in_knowledge:
        if tally.waiting == 1 and only:
            title = only
            parts = [f"{name} memory", "checked and ready" if tally.ready else "waiting for your review"]
        else:
            title = f"{name} memory: {tally.waiting} to review"
            parts = [f"{tally.waiting} {'proposal' if tally.waiting == 1 else 'proposals'} to review"]
            if tally.ready:
                parts.append(f"{tally.ready} checked and ready")
    else:
        parts = [f"{tally.ready} ready to decide"] if tally.ready else []
        parts.append(f"{tally.waiting} waiting")
    return {
        "kind": KIND,
        "event_key": event_key(domain_id),
        "title": title[:200],
        "body": " · ".join(parts),
        "url": KNOWLEDGE_REVIEW_URL if in_knowledge else review_url(name),
        "target_type": TARGET_TYPE,
        "target_id": domain_id,
    }


def _only_title(proposals: list[dict[str, Any]], curated: frozenset[str], domain_id: str) -> str | None:
    from src.corporate_memory.curator_queue import decidable_domains

    for proposal in proposals:
        if domain_id in decidable_domains(proposal, curated):
            payload = proposal.get("payload") or {}
            title = str(proposal.get("title") or payload.get("title") or "").strip()
            return title or None
    return None


def _close(user_id: str, domain_id: str, resolution: str) -> None:
    from src.repositories import notifications_inbox_repo, rolling_notification_counts_repo

    notifications_inbox_repo().resolve_for_user(user_id, event_key(domain_id), resolution)
    rolling_notification_counts_repo().set(user_id, event_key(domain_id), 0)


def _domain_names() -> dict[str, str]:
    from src.repositories import memory_domains_repo

    return {str(row["id"]): str(row["name"]) for row in memory_domains_repo().list(limit=10000)}


def run_curator_notifications(admin_ids: set[str]) -> dict[str, Any]:
    from app.services.rolling_notify import announce_count
    from src.corporate_memory.curation import curator_tools_on
    from src.corporate_memory.curator_queue import open_memory_proposals, tally_by_domain
    from src.corporate_memory.delivery import delivery_enabled
    from src.corporate_memory.who_decides import curated_domains_by_person
    from src.repositories import notifications_inbox_repo

    from app.instance_config import get_knowledge_enabled

    open_items = notifications_inbox_repo().open_target_pairs(KIND, TARGET_TYPE)
    if not ((curator_tools_on() or get_knowledge_enabled()) and delivery_enabled()):
        for user_id, domain_id in open_items:
            _close(user_id, domain_id, SWITCHED_OFF)
        return {"status": "off", "closed": len(open_items)}
    curators = {uid: domains for uid, domains in curated_domains_by_person().items() if uid not in admin_ids}
    for user_id, domain_id in open_items:
        if domain_id not in curators.get(user_id, frozenset()):
            _close(user_id, domain_id, NOT_YOURS)
    proposals = open_memory_proposals()
    names = _domain_names()
    announced = 0
    in_knowledge: dict[str, bool] = {}
    for user_id, curated in curators.items():
        for domain_id, tally in tally_by_domain(proposals, curated).items():
            if domain_id not in names or (tally.waiting == 0 and (user_id, domain_id) not in open_items):
                continue
            knows = in_knowledge.setdefault(user_id, _in_knowledge(user_id))
            only = _only_title(proposals, curated, domain_id) if knows and tally.waiting == 1 else None
            payload = _payload(domain_id, names[domain_id], tally, knows, only)
            if announce_count(user_id, payload, tally.waiting, resolution=NOTHING_LEFT, armed_by=tally.ready):
                announced += 1
    return {"status": "ok", "curators": len(curators), "announced": announced}


def _role_payload(domain_id: str, name: str, group_id: str, in_knowledge: bool = False) -> dict[str, Any]:
    return {
        "kind": ROLE_KIND,
        "event_key": role_event_key(domain_id, group_id),
        "title": f"You now curate {name}"[:200],
        "body": f"Proposals for {name} will wait for you in "
        + ("Knowledge → Memory." if in_knowledge else "Improvement → Review."),
        "url": KNOWLEDGE_REVIEW_URL if in_knowledge else review_url(name),
        "target_type": TARGET_TYPE,
        "target_id": domain_id,
    }


def notify_new_curators(domain_id: str, group_id: str) -> int:
    from app.notifications import publish_notification
    from src.corporate_memory.curation import curator_tools_on
    from src.repositories import memory_domains_repo, user_group_members_repo
    from src.service_accounts import is_person

    if not curator_tools_on():
        return 0
    domain = memory_domains_repo().get(domain_id)
    if domain is None:
        return 0
    told = 0
    for member in user_group_members_repo().list_members_for_group(group_id):
        if member.get("active") is not False and is_person(member):
            payload = _role_payload(domain_id, str(domain["name"]), group_id, _in_knowledge(str(member["id"])))
            publish_notification(str(member["id"]), payload)
            told += 1
    return told
