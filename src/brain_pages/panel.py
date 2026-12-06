from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from src.brain_pages.load import EVIDENCE_LIMIT, HIDDEN_EVIDENCE, org_reader

ITEM_ACTIVE = "active"
ITEM_RETIRED = "retired"
ACTION_CREATE = "create"
ACTION_RETIRE = "retire"
TARGET_KIND_MEMORY = "memory"


def _receives_all(user: Any, rows: list[dict]) -> bool:
    from src.corporate_memory.delivery import admits, audience_for, sharepoint_readable

    audience = replace(audience_for(user), dismissed=frozenset())
    if not all(admits(audience, row) for row in rows):
        return False
    return len(sharepoint_readable(audience, rows)) == len(rows)


def receives(user: Any, item: Mapping[str, Any]) -> bool:
    return _receives_all(user, [{**item, "status": ITEM_ACTIVE}])


def revision_admitted(user: Any, item: Mapping[str, Any], revision: Mapping[str, Any]) -> bool:
    rows = [
        {**item, "status": ITEM_ACTIVE},
        {
            "id": item["id"],
            "revision": revision["revision"],
            "scope": revision.get("scope"),
            "domain_ids": list(revision.get("domain_ids") or []),
            "status": ITEM_ACTIVE,
        },
    ]
    return _receives_all(user, rows)


def _source_proposals(item: Mapping[str, Any], revision: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    if item.get("status") == ITEM_RETIRED and int(item.get("revision") or 0) == int(revision["revision"]):
        if item.get("retired_by_proposal_id"):
            found.append(str(item["retired_by_proposal_id"]))
    if revision.get("proposal_id"):
        found.append(str(revision["proposal_id"]))
    return list(dict.fromkeys(found))


def evidence_rows(user: Any, item_id: str, revision: int) -> list[dict] | None:
    from src.repositories import improvement_proposals_repo, memory_items_repo

    items = memory_items_repo()
    item = items.get(item_id, reader=org_reader())
    if item is None or item.get("status") not in (ITEM_ACTIVE, ITEM_RETIRED):
        return None
    shown = next(
        (r for r in items.list_revisions(item_id, reader=org_reader()) if int(r["revision"]) == revision), None
    )
    if shown is None or not revision_admitted(user, item, shown):
        return None
    from src.corporate_memory.review import hidden_proposal_ids

    found = _source_proposals(item, shown)
    held = hidden_proposal_ids(found, str(user.get("id") or "")) if found else set()
    proposals = [pid for pid in found if pid not in held]
    if not proposals:
        return []
    order = {proposal_id: index for index, proposal_id in enumerate(proposals)}
    rows = improvement_proposals_repo().evidence_for_proposals(proposals, limit=EVIDENCE_LIMIT, reader=org_reader())
    kept = [r for r in rows if r.get("withdrawn_at") is None and r.get("evidence_kind") not in HIDDEN_EVIDENCE]
    return sorted(kept, key=lambda r: order.get(str(r.get("proposal_id")), len(order)))


def fits_panel(row: Mapping[str, Any], audience_key: str, sharing: Any) -> bool:
    from src.brain_pages.audience import brains_for
    from src.corporate_memory.owner_handoff import passed

    payload = row.get("payload") or {}
    if row.get("target_kind") != TARGET_KIND_MEMORY or payload.get("admin_only") is True or passed(row):
        return False
    if row.get("action") == ACTION_RETIRE:
        return True
    return any(
        b.key == audience_key for b in brains_for(payload.get("scope"), payload.get("domain_ids") or [], sharing)
    )


def _comment_proposals(page_id: str, seen: set[str]) -> list[dict]:
    from src.brain_pages.comments import STRUCTURE, capture_id
    from src.repositories import brain_pages_repo, improvement_proposals_repo, memory_signals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    repo = brain_pages_repo()
    captures: list[str] = []
    for link in repo.comment_links_for_page(page_id):
        if link.get("kind") == STRUCTURE:
            continue
        thread_id = str(link["thread_id"])
        captures.append(capture_id(thread_id))
        captures += [capture_id(thread_id, str(row["item_id"])) for row in repo.link_items(thread_id)]
    linked = dict.fromkeys(memory_signals_repo().proposals_by_capture(captures, reader=org_reader()).values())
    rows = improvement_proposals_repo().by_ids([pid for pid in linked if pid not in seen], reader=org_reader())
    return [r for r in rows if r.get("action") == ACTION_CREATE and r.get("status") in OPEN_STATUSES]


def _suggestion(row: Mapping[str, Any], current: Mapping[str, Any] | None) -> dict:
    payload = row.get("payload") or {}
    return {
        "proposal_id": row["id"],
        "item_id": row.get("target_id"),
        "action": row["action"],
        "proposed_statement": payload.get("statement"),
        "current_statement": current.get("statement") if current else None,
        "check_state": row["status"],
    }


def page_suggestions(artifact_id: str, may_decide: Callable[[dict], bool]) -> list[dict] | None:
    from src.artifacts.pages import home_page_id
    from src.corporate_memory.sharing import DomainSharing
    from src.repositories import brain_pages_repo, improvement_proposals_repo, memory_items_repo

    repo = brain_pages_repo()
    topic = repo.topic_by_artifact(artifact_id)
    if topic is None:
        return None
    area = next((a for a in repo.areas() if a["slug"] == topic["area_slug"]), None)
    if area is None:
        return []
    sharing = DomainSharing.load()
    item_ids = [str(a["item_id"]) for a in repo.assignments_for_topic(topic["id"])]
    rows = improvement_proposals_repo().open_for_targets(item_ids, reader=org_reader())
    rows += _comment_proposals(home_page_id(artifact_id), {str(r["id"]) for r in rows})
    chosen = sorted(
        (r for r in rows if fits_panel(r, str(area["audience_key"]), sharing) and may_decide(r)),
        key=lambda r: (r["created_at"], str(r["id"])),
    )
    targets = [str(r["target_id"]) for r in chosen if r.get("target_id")]
    current = memory_items_repo().current_many(targets, reader=org_reader())
    return [_suggestion(r, current.get(str(r.get("target_id") or ""))) for r in chosen]
