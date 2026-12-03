from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.brain_pages.audience import Audience, autopilot, proposal_in_brain
from src.corporate_memory.scope import MemoryReader

ITEM_ACTIVE = "active"
MAX_REQUESTS = 20
MAX_REQUEST_CHARS = 500
EVIDENCE_LIMIT = 1000
HIDDEN_EVIDENCE = ("withdrawal", "recheck")
DOMAIN_SCAN = 5000


def org_reader() -> MemoryReader:
    return MemoryReader.organisation()


def domain_names() -> dict[str, str]:
    from src.repositories import memory_domains_repo

    return {str(row["id"]): str(row["name"]) for row in memory_domains_repo().list(limit=DOMAIN_SCAN)}


def active_org_items() -> list[dict]:
    from src.repositories import instance_mirror_repo, memory_items_repo

    rows = memory_items_repo().list_active_for_delivery(reader=org_reader())
    copied = instance_mirror_repo().copied_ids("memory_items", [str(row["id"]) for row in rows])
    rows = [row for row in rows if str(row["id"]) not in copied]
    names = domain_names() if rows else {}
    return [
        {
            **row,
            "current_revision": row.get("revision"),
            "domain_names": [names[d] for d in row.get("domain_ids") or [] if d in names],
        }
        for row in rows
        if row.get("status") == ITEM_ACTIVE
    ]


class People:
    def __init__(self) -> None:
        self._known: dict[str, dict] = {}

    def get(self, user_id: Any) -> dict:
        from src.repositories import users_repo

        key = str(user_id or "")
        if not key:
            return {}
        if key not in self._known:
            self._known[key] = dict(users_repo().get_by_id(key) or {})
        return self._known[key]


def their_words(row: Mapping[str, Any]) -> str:
    quote = str(row.get("evidence_quote") or "")
    if quote or row.get("confirmed_by_user") is not True:
        return quote
    return str(row.get("statement") or "")


def _other_side(proposal: Mapping[str, Any], people: People) -> dict | None:
    from src.corporate_memory.conflict_owner import statement_author

    statement = " ".join(str((proposal.get("payload") or {}).get("statement") or "").split())
    if not statement:
        return None
    author = statement_author(dict(proposal))
    name = str(people.get(author).get("name") or "").strip() if author else ""
    if not name and autopilot():
        name = _names(_proposal_people(proposal), people)
    return {"statement": statement, "who": name or None}


def _proposal_people(proposal: Mapping[str, Any]) -> list[str]:
    from src.company_decisions.open_items import _proposal_authors

    return sorted(_proposal_authors(proposal))


def _names(user_ids: list[str], people: People) -> str:
    from src.service_accounts import is_person

    rows = [people.get(u) for u in user_ids]
    names = [str(r.get("name") or "").strip() for r in rows if r and is_person(r)]
    return " and ".join([n for n in dict.fromkeys(names) if n][:2])


def conflicts_for(
    items: list[dict],
    audience: Audience,
    sharing: Any,
    *,
    people: People | None = None,
    disputed: frozenset[str] | None = None,
) -> dict[str, list[dict]]:
    from src.corporate_memory.conflict_owner import contradicted_item_ids, is_conflict
    from src.repositories import improvement_proposals_repo

    found: dict[str, list[dict]] = {str(item["id"]): [] for item in items}
    if not found:
        return found
    repo = improvement_proposals_repo()
    disputed = repo.disputed_item_ids(reader=org_reader()) if disputed is None else disputed
    people = people or People()
    proposals: dict[str, dict | None] = {}
    for item_id in [i for i in found if i in disputed]:
        for row in repo.open_for_item(item_id, reader=org_reader()):
            if not is_conflict(row) or item_id not in contradicted_item_ids(row):
                continue
            pid = str(row["id"])
            if pid not in proposals:
                proposals[pid] = repo.get(pid, reader=org_reader())
            proposal = proposals[pid]
            if proposal is None or not proposal_in_brain(proposal, audience, sharing):
                continue
            side = _other_side(proposal, people)
            if side is not None and side not in found[item_id]:
                found[item_id].append(side)
    return found


def with_own_views(items: list[dict], people: People) -> list[dict]:
    from src.repositories import memory_items_repo

    disputed = [str(i["id"]) for i in items if i.get("conflicts")]
    if not disputed:
        return items
    teachers = memory_items_repo().teachers(disputed, reader=org_reader())
    out = []
    for item in items:
        names = _names(sorted(teachers.get(str(item["id"]), frozenset())), people)
        out.append({**item, "who": names} if names and item.get("conflicts") else item)
    return out
