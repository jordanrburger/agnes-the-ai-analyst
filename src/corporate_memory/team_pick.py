from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from typing import Any

from src.corporate_memory.knowledge_scope import (
    TEAM_HINT,
    TEAM_HINT_CHOICES_KEY,
    TEAM_HINT_GROUP_KEY,
    load_knowledge_groups,
    several_groups_reason,
    team_hint_scope_on,
)
from src.corporate_memory.policy import SCOPE_HELD_KEY
from src.corporate_memory.scope import ALL, MemoryReader
from src.grant_scopes import EVERYONE
from src.repositories.improvement_proposals_pg import STATUS_DRAFTED, STATUS_VERIFIED, TARGET_KIND_MEMORY

logger = logging.getLogger(__name__)

DOMAIN_GROUP_RULE = "domain_group"
PICKABLE_STATUSES = (STATUS_DRAFTED, STATUS_VERIFIED)


def domain_team_reason(domain: str) -> str:
    return f"the only one of the author's groups granted the {domain} domain"


def _choices(payload: dict[str, Any]) -> list[tuple[str, str]]:
    out = []
    for choice in payload.get(TEAM_HINT_CHOICES_KEY) or []:
        if isinstance(choice, dict) and choice.get("id") and choice.get("name"):
            out.append((str(choice["id"]), str(choice["name"])))
    return out


def waits_for_team(proposal: dict[str, Any]) -> bool:
    payload = proposal.get("payload") or {}
    return (
        (proposal.get("target_kind") or TARGET_KIND_MEMORY) == TARGET_KIND_MEMORY
        and proposal.get("status") in PICKABLE_STATUSES
        and payload.get("audience_hint") == TEAM_HINT
        and payload.get(SCOPE_HELD_KEY) is True
        and not payload.get(TEAM_HINT_GROUP_KEY)
        and str(payload.get("scope") or ALL) == ALL
        and len(payload.get("domain_ids") or []) == 1
        and bool(_choices(payload))
    )


def domain_team(choices: Sequence[tuple[str, str]], granted: Collection[str]) -> tuple[str, str] | None:
    fitting = [(group_id, name) for group_id, name in choices if group_id in granted]
    return fitting[0] if len(fitting) == 1 else None


def _granted_groups(domain_id: str) -> set[str]:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo

    return {
        str(grant["group_id"])
        for grant in resource_grants_repo().list_all(resource_type=ResourceType.MEMORY_DOMAIN.value)
        if grant["resource_id"] == domain_id and grant.get("scope") != EVERYONE
    }


def _backers(proposal: dict[str, Any]) -> set[str]:
    return {
        str(e["user_id"])
        for e in proposal.get("evidence") or []
        if e.get("user_id") and e.get("withdrawn_at") is None and e.get("confirmed_by_user") is not False
    }


def _team_for(proposal: dict[str, Any]) -> tuple[str, str, frozenset[str]] | None:
    from src.repositories import user_group_members_repo, user_groups_repo

    payload = proposal.get("payload") or {}
    team = domain_team(_choices(payload), _granted_groups(str(payload["domain_ids"][0])))
    if team is None or user_groups_repo().get(team[0]) is None:
        return None
    members = frozenset(user_group_members_repo().list_active_member_ids_by_group([team[0]]).get(team[0], []))
    return (*team, members)


def _backed_within(proposal: dict[str, Any], members: frozenset[str]) -> bool:
    backers = _backers(proposal)
    return bool(backers) and backers <= members


def _picked_reason(payload: dict[str, Any], group: str, why: str) -> str:
    held = several_groups_reason([name for _, name in _choices(payload)])
    kept = str(payload.get("reason") or "").replace(held, "").strip()
    picked = f"It was hinted as one team's knowledge, so it reaches only {group}, {why}. A person can still change it."
    return f"{kept} {picked}".strip()


def _domain_name(domain_id: str) -> str:
    from src.repositories import memory_domains_repo

    domain = memory_domains_repo().get(domain_id)
    return str((domain or {}).get("name") or domain_id)


def pick_team(proposal_id: str) -> bool:
    from src.repositories import improvement_proposals_repo, memory_items_repo

    if not team_hint_scope_on() or load_knowledge_groups() is not None:
        return False
    proposals = improvement_proposals_repo()
    proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
    if proposal is None or not waits_for_team(proposal):
        return False
    team = _team_for(proposal)
    if team is None:
        return False
    group_id, name, members = team
    domain_id = str((proposal.get("payload") or {})["domain_ids"][0])
    domain = _domain_name(domain_id)
    reader = MemoryReader.organisation()
    with memory_items_repo().transaction() as conn:
        locked = proposals.lock(proposal_id, conn=conn)
        if locked is None:
            return False
        current = {**locked, "evidence": proposals.evidence_rows(proposal_id, conn=conn, reader=reader)}
        payload = locked.get("payload") or {}
        if not waits_for_team(current) or payload["domain_ids"][0] != domain_id:
            return False
        if not _backed_within(current, members):
            return False
        proposals.set_payload_value(proposal_id, "scope", f"group:{group_id}", conn=conn)
        why = domain_team_reason(domain)
        team_group = {"id": group_id, "name": name, "rule": DOMAIN_GROUP_RULE, "domain_id": domain_id, "reason": why}
        proposals.set_payload_value(proposal_id, TEAM_HINT_GROUP_KEY, team_group, conn=conn)
        proposals.set_payload_value(proposal_id, "reason", _picked_reason(payload, name, why), conn=conn)
        proposals.set_payload_value(proposal_id, SCOPE_HELD_KEY, None, conn=conn)
        if locked["status"] == STATUS_VERIFIED:
            proposals.requeue_for_evaluation(proposal_id, statuses=(STATUS_VERIFIED,), conn=conn)
    logger.info("memory team pick: proposal %s reaches only %s", proposal_id, name)
    return True
