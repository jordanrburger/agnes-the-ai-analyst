from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_memory_config
from src.corporate_memory.allocation import greedy
from src.corporate_memory.candidates import CANDIDATE_ID_PREFIX
from src.corporate_memory.overlay import CandidateOverlay, CheckDelivery, apply_overlay
from src.corporate_memory.scope import ALL, MemoryReader
from src.corporate_memory.source_gaps import defined_term_guard_on
from src.memory_rules import item_identity, one_line
from src.repositories import use_pg

AUDIENCE_ALL = ALL
DEFINITIONS_COME_FIRST = (
    "These items add to the agreed metric definitions and do not replace them. When an item differs from a "
    "definition, use the definition and say that this team's rule differs."
)
GROUP_PREFIX = "group:"
CHARS_PER_TOKEN = 4
RECENT_USE_DAYS = 30
ITEM_ACTIVE = "active"


@dataclass(frozen=True)
class DeliveryAudience:
    reader: MemoryReader
    domain_ids: frozenset[str] | None
    restricted: bool = False
    dismissed: frozenset[str] = frozenset()
    scope: Any = field(default=None, compare=False)


def sharepoint_readable(
    audience: DeliveryAudience, items: Sequence[dict], overlay: CandidateOverlay | None = None
) -> list[dict]:
    from src.corporate_memory.proposal_dependencies import readable_candidates
    from src.sharepoint_access.manifest import readable_memory_items

    candidates = overlay.row_ids() if overlay else frozenset()
    kept = readable_memory_items(audience.scope, [i for i in items if i["id"] not in candidates])
    kept += readable_candidates(audience.scope, [i for i in items if i["id"] in candidates])
    keep = {id(i) for i in kept}
    return [i for i in items if id(i) in keep]


def delivery_enabled() -> bool:
    return get_memory_config() is not None and use_pg()


def _granted(audience: DeliveryAudience, domain_id: str) -> bool:
    return audience.domain_ids is None or domain_id in audience.domain_ids


def admits(audience: DeliveryAudience, item: Mapping, *, domain_id: str | None = None) -> bool:
    if item.get("status") != ITEM_ACTIVE or item.get("id") in audience.dismissed:
        return False
    if not audience.reader.admits(str(item.get("scope") or "")):
        return False
    domains = {str(d) for d in item.get("domain_ids") or []}
    if domain_id is not None:
        return domain_id in domains and _granted(audience, domain_id)
    if not domains:
        return not audience.restricted
    return any(_granted(audience, d) for d in domains)


def token_estimate(item: Mapping) -> int:
    block = f"---\n## {item.get('title') or ''}\n{item_identity(dict(item))}\n{item.get('statement') or ''}\n"
    return -(-len(block) // CHARS_PER_TOKEN)


def _freshness(item: Mapping) -> float:
    updated = item.get("updated_at")
    return updated.timestamp() if isinstance(updated, datetime) else 0.0


def rank_items(
    items: Sequence[Mapping], *, support: Mapping[str, int], recent_use: Mapping[str, int]
) -> list[Mapping]:
    return sorted(
        items,
        key=lambda i: (-support.get(i["id"], 0), -recent_use.get(i["id"], 0), -_freshness(i), i["id"]),
    )


def core_set(
    items: Sequence[Mapping],
    *,
    support: Mapping[str, int],
    recent_use: Mapping[str, int],
    budget_tokens: int,
) -> list[Mapping]:
    return greedy(rank_items(items, support=support, recent_use=recent_use), token_estimate, budget_tokens)


def bundle_item(item: Mapping) -> dict:
    updated = item.get("updated_at")
    return {
        "id": item["id"],
        "revision": item["revision"],
        "title": item.get("title") or "",
        "content": item.get("statement") or "",
        "scope": item.get("scope") or ALL,
        "audience": item.get("scope") or ALL,
        "domain_ids": list(item.get("domain_ids") or []),
        "updated_at": updated.isoformat() if isinstance(updated, datetime) else updated,
        **({"disputed": True} if item.get("disputed") else {}),
    }


def render_domain_bundle(domain: Mapping, items: Sequence[Mapping]) -> str:
    lines = [f"# {one_line(domain.get('name')) or one_line(domain.get('slug'))}", ""]
    if domain.get("description"):
        lines += [str(domain["description"]), ""]
    ordered = sorted(items, key=lambda i: i["id"])
    if not ordered:
        lines.append("_No items in this domain yet._")
        return "\n".join(lines).rstrip() + "\n"
    if defined_term_guard_on():
        lines += [DEFINITIONS_COME_FIRST, ""]
    lines += ["## Approved", ""]
    for item in ordered:
        lines += [
            f"### {one_line(item.get('title')) or 'Untitled'}",
            item_identity(item),
            "",
            str(item.get("statement") or ""),
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def domain_bundle_md5(body: str) -> str:
    return hashlib.md5(body.encode("utf-8"), usedforsecurity=False).hexdigest()


def _people_behind(principal: Any) -> list[str]:
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

    if isinstance(principal, SessionPrincipal):
        people = list(principal.participant_user_ids)
    elif isinstance(principal, AgentPrincipal):
        people = [principal.owner_user_id, principal.caller_user_id]
    elif isinstance(principal, DataAppViewerPrincipal):
        people = [principal.owner_user_id, principal.viewer_user_id]
    else:
        people = []
    return [p for p in dict.fromkeys(people) if p]


def dismissed_by_all(people: Sequence[str]) -> frozenset[str]:
    from src.repositories import memory_items_repo

    if not people or not delivery_enabled():
        return frozenset()
    return memory_items_repo().dismissed_ids_for(people, reader=MemoryReader.organisation())


def audience_for(subject: Any) -> DeliveryAudience:
    from app.auth.elevation import admin_reach
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, users_repo
    from src.sharepoint_access.scope import read_scope_for_request

    scope = read_scope_for_request(subject)
    members = user_group_members_repo()
    if isinstance(subject, PRINCIPAL_TYPES):
        shared: frozenset[str] | None = None
        people = _people_behind(subject)
        for person in people:
            group_ids = frozenset(members.list_groups_for_user(person))
            shared = group_ids if shared is None else shared & group_ids
        return DeliveryAudience(
            reader=MemoryReader.member(shared or ()),
            domain_ids=frozenset(subject.intersection.get(ResourceType.MEMORY_DOMAIN.value, frozenset())),
            restricted=True,
            dismissed=dismissed_by_all(people),
            scope=scope,
        )
    user_id = subject.get("id") if isinstance(subject, dict) else None
    if not user_id or not users_repo().get_by_id(user_id):
        return DeliveryAudience(
            reader=MemoryReader.member(()), domain_ids=frozenset(), restricted=True, scope=scope
        )
    reader = MemoryReader.member(members.list_groups_for_user(user_id))
    dismissed = dismissed_by_all([user_id])
    if admin_reach(user_id):
        return DeliveryAudience(reader=reader, domain_ids=None, dismissed=dismissed, scope=scope)
    granted = resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.MEMORY_DOMAIN.value)
    return DeliveryAudience(reader=reader, domain_ids=frozenset(granted), dismissed=dismissed, scope=scope)


def memory_items_rows_for(item_ids: Sequence[str | None]) -> dict[str, dict]:
    from src.repositories import memory_items_repo

    wanted = {i for i in item_ids if i}
    if not wanted:
        return {}
    rows = memory_items_repo().list_active_for_delivery(reader=MemoryReader.organisation())
    return {row["id"]: row for row in rows if row["id"] in wanted}


def disputed_item_ids() -> frozenset[str]:
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().disputed_item_ids(reader=MemoryReader.organisation())


def mark_disputed(items: Sequence[dict], disputed: frozenset[str] | None = None) -> list[dict]:
    if disputed is None:
        disputed = disputed_item_ids() if items else frozenset()
    return [{**item, "disputed": item["id"] in disputed} for item in items]


def select_items(
    audience: DeliveryAudience,
    *,
    domain_id: str | None = None,
    overlay: CandidateOverlay | None = None,
    disputed: bool = False,
) -> list[dict]:
    from src.repositories import memory_items_repo

    base_reader = audience.reader if overlay is None else MemoryReader.organisation()
    rows = apply_overlay(memory_items_repo().list_active_for_delivery(reader=base_reader), overlay)
    chosen = sharepoint_readable(audience, [item for item in rows if admits(audience, item, domain_id=domain_id)], overlay)
    return mark_disputed(chosen) if disputed and overlay is None else chosen


def _with_candidate_support(base: Mapping[str, int], overlay: CandidateOverlay | None) -> dict[str, int]:
    candidate = overlay.support if overlay else {}
    return {**base, **{k: max(v, base.get(k, 0)) for k, v in candidate.items()}}


def agent_bundle(
    subject: Any, *, budget_tokens: int | None, now: datetime | None = None, delivery: CheckDelivery | None = None
) -> dict:
    from src.repositories import memory_item_usage_repo, memory_items_repo

    audience = delivery.audience if delivery else audience_for(subject)
    overlay = delivery.overlay if delivery else None
    items = select_items(audience, overlay=overlay, disputed=delivery is None)
    ids = [item["id"] for item in items if not item["id"].startswith(CANDIDATE_ID_PREFIX)]
    clock = now or datetime.now(UTC)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=UTC)
    support = _with_candidate_support(memory_items_repo().support_counts(ids, reader=audience.reader), overlay)
    recent = memory_item_usage_repo().recent_use_counts(ids, since=clock - timedelta(days=RECENT_USE_DAYS), until=clock, reader=audience.reader)
    ranked = rank_items(items, support=support, recent_use=recent)
    chosen = ranked if budget_tokens is None else greedy(ranked, token_estimate, budget_tokens)
    return {
        "mandatory": [],
        "approved": [bundle_item(item) for item in chosen],
        "token_estimate": sum(token_estimate(item) for item in chosen),
        "token_budget": budget_tokens,
    }


def domain_bundle_from(
    audience: DeliveryAudience,
    domain: Mapping,
    items: Sequence[Mapping],
    disputed: frozenset[str] | None = None,
) -> tuple[str, list[dict]]:
    domain_id = str(domain["id"])
    selected = mark_disputed(
        sharepoint_readable(audience, [dict(item) for item in items if admits(audience, item, domain_id=domain_id)]),
        disputed,
    )
    return render_domain_bundle(domain, selected), selected


def domain_bundle(audience: DeliveryAudience, domain: Mapping) -> tuple[str, list[dict]]:
    from src.repositories import memory_items_repo

    return domain_bundle_from(audience, domain, memory_items_repo().list_active_for_delivery(reader=audience.reader))
