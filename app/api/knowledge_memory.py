from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth.dependencies import require_person_credential
from app.auth.group_sources import group_labels
from src.corporate_memory.check_sessions import check_blocked_scopes
from src.corporate_memory.conflict_owner import contradicted_item_ids, is_conflict, item_domains, reached_item_ids
from src.corporate_memory.curation import curated_domain_ids, may_approve, sees_domains, sees_proposal
from src.corporate_memory.curator_queue import open_memory_proposals
from src.corporate_memory.delivery import audience_for, delivery_enabled, select_items
from src.corporate_memory.scope import MemoryReader
from src.repositories import (
    RequiresPostgresBackend,
    company_decisions_repo,
    improvement_proposals_repo,
    memory_domains_repo,
    memory_items_repo,
    use_pg,
    user_groups_repo,
    users_repo,
)
from src.repositories.improvement_proposals_pg import STATUS_APPLIED
from src.repositories.memory_items_pg import ItemFilter

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

MAX_ITEMS = 1000
PAGE_SIZE = 1000
VERIFIED = "verified"
FAILING = "failing"
PROPOSED_STATEMENT_ACTIONS = ("create", "update")


class KnowledgeMemoryConflictSide(BaseModel):
    kind: Literal["item", "proposal"] = Field(
        description="`item`: another memory item the viewer can see; `proposal`: a statement waiting for review, "
        "shown only to reviewers who can see that proposal."
    )
    id: str
    title: str
    statement: str


class KnowledgeMemorySettledBy(BaseModel):
    decision_id: str
    title: str
    status: Literal["applied", "pending"] = Field(
        description="`applied`: the decision's retirement of this item went through; `pending`: it waits for a reviewer."
    )


class KnowledgeMemoryItemOut(BaseModel):
    id: str
    title: str
    statement: str
    state: Literal["active", "retired"]
    verification: str
    checked_at: str | None = Field(description="When the item last passed or failed its check, or null.")
    disputed: bool
    dismissed: bool = Field(description="The viewer dismissed it; it no longer reaches them.")
    reaches_me: bool = Field(description="The item reaches the viewer, so they can dismiss and restore it.")
    domain_ids: list[str]
    domain_names: list[str]
    domain_slugs: list[str] = Field(description="The area slugs, in the order of `domain_names`.")
    scope: str
    applies_to: str = Field(
        description="Who the item reaches, in words: Company, a group's name, Just you, or Only <person>."
    )
    evidence_count: int
    updated_at: str | None
    retired_at: str | None
    conflicts_with: list[KnowledgeMemoryConflictSide]
    settled_by: KnowledgeMemorySettledBy | None = Field(
        description="The company decision that retires this item, when the viewer can see that decision."
    )
    review_proposal_id: str | None = Field(
        description="An open proposal about this item that the viewer may decide; null for everyone else."
    )
    needs_action: bool = Field(description="A conflict or a proposal on this item waits for the viewer to decide.")
    can_retire: bool
    in_my_areas: bool = Field(
        description="The viewer is an admin or curates one of the item's areas, so they may open its review page."
    )
    check_blocked: Literal["group_unavailable"] | None = Field(
        None,
        description="Why the item's checks cannot run: group_unavailable when it is shared with a group that was "
        "deleted or has no active members. Null otherwise, and always null while the `memory_group_checks` switch "
        "is off.",
    )


class KnowledgeMemoryItemsOut(BaseModel):
    role: Literal["admin", "curator", "member"]
    curated_domain_ids: list[str] | None = Field(description="Null for an admin, who curates every area.")
    truncated: bool = Field(description=f"More than {MAX_ITEMS} items matched; the newest are listed.")
    items: list[KnowledgeMemoryItemOut]


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _newest(item: dict[str, Any]) -> tuple[str, str]:
    return str(_iso(item.get("updated_at")) or ""), item["id"]


def all_items(scope: ItemFilter) -> list[dict[str, Any]]:
    items = memory_items_repo()
    out: list[dict[str, Any]] = []
    after: tuple[datetime, str] | None = None
    while True:
        page = items.page_items(scope, limit=PAGE_SIZE, after=after, reader=MemoryReader.organisation())
        out.extend(page)
        if len(page) < PAGE_SIZE:
            return out
        after = (page[-1]["updated_at"], page[-1]["id"])


def visible_item_ids(user: dict) -> set[str]:
    if not delivery_enabled():
        return set()
    rows, _ = _gather(user)
    seen = set(rows)
    curated = curated_domain_ids(user)
    if curated is None or curated:
        scope = ItemFilter(visible_domain_ids=None if curated is None else tuple(sorted(curated)))
        seen.update(item["id"] for item in all_items(scope))
    return seen


def _gather(user: dict) -> tuple[dict[str, dict[str, Any]], set[str]]:
    audience = audience_for(user)
    reached = select_items(replace(audience, dismissed=frozenset()))
    dismissed = {item["id"] for item in reached if item["id"] in audience.dismissed}
    return {item["id"]: item for item in reached}, dismissed


def _settled(user: dict, item_ids: Sequence[str]) -> dict[str, KnowledgeMemorySettledBy]:
    from app.instance_config import get_company_decisions_enabled
    from src.company_decisions.rights import can_see, visibility

    if not get_company_decisions_enabled():
        return {}
    links = improvement_proposals_repo().retire_decisions_for_items(item_ids, reader=MemoryReader.organisation())
    if not links:
        return {}
    wanted = {decision_id for found in links.values() for decision_id, _ in found}
    decisions = company_decisions_repo().get_many(wanted)
    view = visibility(user, person_credential=True)
    out: dict[str, KnowledgeMemorySettledBy] = {}
    for item_id, found in links.items():
        for decision_id, status in found:
            row = decisions.get(decision_id)
            if row is not None and can_see(view, row):
                out[item_id] = KnowledgeMemorySettledBy(
                    decision_id=decision_id,
                    title=row["title"],
                    status="applied" if status == STATUS_APPLIED else "pending",
                )
                break
    return out


def _proposal_side(proposal: dict[str, Any]) -> KnowledgeMemoryConflictSide | None:
    payload = proposal.get("payload") or {}
    if proposal.get("action") not in PROPOSED_STATEMENT_ACTIONS or not payload.get("statement"):
        return None
    return KnowledgeMemoryConflictSide(
        kind="proposal",
        id=proposal["id"],
        title=str(payload.get("title") or proposal.get("subject") or ""),
        statement=str(payload["statement"]),
    )


def _applies_to(scopes: set[str], viewer_id: str | None) -> dict[str, str]:
    labels: dict[str, str] = {}
    for scope in scopes:
        if scope == "all":
            labels[scope] = "Company"
        elif scope.startswith("group:"):
            group = user_groups_repo().get(scope.removeprefix("group:"))
            labels[scope] = group_labels.group_label(group) if group and group.get("name") else "A group"
        elif scope.startswith("user:"):
            owner = scope.removeprefix("user:")
            if owner == viewer_id:
                labels[scope] = "Just you"
            else:
                person = users_repo().get_by_id(owner)
                who = (person or {}).get("name") or (person or {}).get("email") or "one person"
                labels[scope] = f"Only {who}"
        else:
            labels[scope] = "Company"
    return labels


def _item_row(
    item: dict[str, Any],
    *,
    applies: dict[str, str],
    curated: set[str] | None,
    reach_ids: set[str],
    dismissed: set[str],
    disputed: frozenset[str],
    names: dict[str, str],
    slugs: dict[str, str],
    counts: dict[str, int],
    rows: dict[str, dict[str, Any]],
    conflicts: dict[str, list[dict[str, Any]]],
    waiting: dict[str, list[dict[str, Any]]],
    decidable_ids: set[str],
    settled: dict[str, KnowledgeMemorySettledBy],
    reviewer: bool,
    blocked: frozenset[str],
) -> KnowledgeMemoryItemOut:
    item_id = item["id"]
    domain_ids = [str(d) for d in item.get("domain_ids") or []]
    sides: list[KnowledgeMemoryConflictSide] = []
    for proposal in conflicts.get(item_id, []):
        for other_id in reached_item_ids(proposal):
            other = rows.get(other_id)
            if other_id != item_id and other is not None and all(s.id != other_id for s in sides):
                sides.append(
                    KnowledgeMemoryConflictSide(
                        kind="item",
                        id=other_id,
                        title=str(other.get("title") or ""),
                        statement=str(other.get("statement") or ""),
                    )
                )
        side = _proposal_side(proposal) if reviewer and sees_proposal(curated, proposal) else None
        if side is not None and all(s.id != side.id for s in sides):
            sides.append(side)
    decidable = [p for p in [*conflicts.get(item_id, []), *waiting.get(item_id, [])] if p["id"] in decidable_ids]
    can_retire = (
        reviewer
        and item.get("status") == "active"
        and (curated is None or (bool(domain_ids) and set(domain_ids) <= curated))
    )
    return KnowledgeMemoryItemOut(
        id=item_id,
        title=str(item.get("title") or ""),
        statement=str(item.get("statement") or ""),
        state="active" if item.get("status") == "active" else "retired",
        verification=str(item.get("verification") or "unverified"),
        checked_at=_iso(item.get("last_checked_at")),
        disputed=item_id in disputed,
        dismissed=item_id in dismissed,
        reaches_me=item_id in reach_ids,
        domain_ids=domain_ids,
        domain_names=[names[d] for d in domain_ids if d in names],
        domain_slugs=[slugs[d] for d in domain_ids if d in names],
        scope=str(item.get("scope") or "all"),
        applies_to=applies.get(str(item.get("scope") or "all"), "Company"),
        evidence_count=counts.get(item_id, 0),
        updated_at=_iso(item.get("updated_at")),
        retired_at=_iso(item.get("retired_at")),
        conflicts_with=sides,
        settled_by=settled.get(item_id),
        review_proposal_id=decidable[0]["id"] if decidable else None,
        needs_action=bool(decidable),
        can_retire=can_retire,
        in_my_areas=reviewer and (curated is None or bool(set(domain_ids) & curated)),
        check_blocked="group_unavailable"
        if item.get("status") == "active" and str(item.get("scope") or "all") in blocked
        else None,
    )


def _by_item(proposals: Sequence[dict[str, Any]], ids_of: Any) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for proposal in proposals:
        for item_id in ids_of(proposal):
            found.setdefault(item_id, []).append(proposal)
    return found


@router.get(
    "/memory-items",
    response_model=KnowledgeMemoryItemsOut,
    description="The memory items the viewer sees in Knowledge: what reaches them, plus everything in the areas they curate. A member sees the items that reach them, with the ones they dismissed marked `dismissed`. A curator also sees every item, whatever its status, in the areas they curate. An admin sees every item. Behind the `knowledge` switch (`404 knowledge_not_enabled` while off). Each row carries the area names, the conversations that taught it, the other side of a conflict (only what the viewer may see), the company decision that retires it when the viewer can see that decision, and for reviewers the open proposal to decide. Newest first, at most 1000.",
)
def list_knowledge_memory_items(user: dict = Depends(require_person_credential)) -> KnowledgeMemoryItemsOut:
    from app.instance_config import get_knowledge_enabled

    if not get_knowledge_enabled():
        raise HTTPException(status_code=404, detail="knowledge_not_enabled")
    if not use_pg():
        raise RequiresPostgresBackend("knowledge memory items")
    curated = curated_domain_ids(user)
    role: Literal["admin", "curator", "member"] = "admin" if curated is None else "curator" if curated else "member"
    if not delivery_enabled():
        return KnowledgeMemoryItemsOut(
            role=role,
            curated_domain_ids=None if curated is None else sorted(curated),
            truncated=False,
            items=[],
        )
    rows, dismissed = _gather(user)
    reach_ids = set(rows)
    reviewer = role != "member"
    proposals = open_memory_proposals(include_admin_only=True)
    seen = [p for p in proposals if curated is None or (p.get("payload") or {}).get("admin_only") is not True]
    disputed = frozenset(i for p in seen if is_conflict(p) for i in contradicted_item_ids(p))
    if reviewer:
        seen = [p for p in seen if sees_proposal(curated, p)]
    conflicts = _by_item([p for p in seen if is_conflict(p)], contradicted_item_ids)
    waiting = _by_item(seen if reviewer else [], reached_item_ids)
    decidable_ids: set[str] = set()
    needed: set[str] = set()
    page_full = False
    items = memory_items_repo()
    if reviewer:
        domains = item_domains([i for p in seen for i in reached_item_ids(p)])
        decidable = [p for p in seen if may_approve(curated, p, domains)]
        decidable_ids = {p["id"] for p in decidable}
        needed = {i for p in decidable for i in reached_item_ids(p)}
        scope = ItemFilter(visible_domain_ids=None if curated is None else tuple(sorted(curated)))
        page = items.page_items(scope, limit=MAX_ITEMS + 1, reader=MemoryReader.organisation())
        page_full = len(page) > MAX_ITEMS
        for item in page[:MAX_ITEMS]:
            rows.setdefault(item["id"], item)
        missing = [i for i in needed if i not in rows]
        for item_id, item in items.current_many(missing, reader=MemoryReader.organisation()).items():
            if sees_domains(curated, item.get("domain_ids") or []):
                rows[item_id] = item
    must = sorted((i for i in rows.values() if i["id"] in needed), key=_newest, reverse=True)
    rest = sorted((i for i in rows.values() if i["id"] not in needed), key=_newest, reverse=True)
    truncated = page_full or len(rest) > MAX_ITEMS
    ordered = sorted([*must, *rest[:MAX_ITEMS]], key=_newest, reverse=True)
    kept = {item["id"]: item for item in ordered}
    areas = memory_domains_repo().list(limit=10_000)
    names = {d["id"]: d["name"] for d in areas}
    slugs = {d["id"]: d["slug"] for d in areas}
    counts = items.conversation_counts(list(kept), reader=MemoryReader.organisation()) if kept else {}
    settled = _settled(user, list(kept)) if kept else {}
    applies = _applies_to({str(i.get("scope") or "all") for i in ordered}, user.get("id"))
    blocked = check_blocked_scopes(str(i.get("scope") or "all") for i in ordered if i.get("status") == "active")
    return KnowledgeMemoryItemsOut(
        role=role,
        curated_domain_ids=None if curated is None else sorted(curated),
        truncated=truncated,
        items=[
            _item_row(
                item,
                applies=applies,
                curated=curated,
                reach_ids=reach_ids,
                dismissed=dismissed,
                disputed=disputed,
                names=names,
                slugs=slugs,
                counts=counts,
                rows=kept,
                conflicts=conflicts,
                waiting=waiting,
                decidable_ids=decidable_ids,
                settled=settled,
                reviewer=reviewer,
                blocked=blocked,
            )
            for item in ordered
        ],
    )
