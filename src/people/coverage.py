from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from src.people.hidden import hidden_people, is_hidden
from src.people.place import nameable_agent_ids, without_system_agents
from src.people.search import _is_active
from src.repositories import (
    agent_place_repo,
    agent_questions_repo,
    agents_repo,
    capabilities_repo,
    job_descriptions_repo,
    users_repo,
)
from src.service_accounts import is_person

WINDOW = timedelta(days=7)
AGENT_NO_BACKUP = "agent_no_backup"
OWNER_DEACTIVATED = "owner_deactivated"
NO_BACKUP = "no_backup"
ONLY_HOLDER = "only_holder"


def window_start() -> datetime:
    return datetime.now(UTC) - WINDOW


@dataclass
class Gaps:
    agents: dict[str, str] = field(default_factory=dict)
    people: dict[str, list[tuple[str, str | None]]] = field(default_factory=dict)


def _agent_gaps(caller_id: str, admin: bool, hidden_ids: set[str]) -> dict[str, str]:
    ready = without_system_agents(
        [
            a
            for a in agents_repo().list_for_admin()
            if a.get("deleted_at") is None
            and not a.get("is_default")
            and a.get("status") == "ready"
            and (a.get("owner_user_id") == caller_id or a.get("owner_user_id") not in hidden_ids)
        ]
    )
    allowed = nameable_agent_ids(caller_id, [a["id"] for a in ready], admin=admin)
    ids = [a["id"] for a in ready if a["id"] in allowed]
    if not ids:
        return {}
    backups = agent_questions_repo().backups_for(ids)
    orphaned = {o["id"] for o in agent_place_repo().orphans()} if admin else set()
    found: dict[str, str] = {}
    for agent_id in ids:
        if agent_id in orphaned:
            found[agent_id] = OWNER_DEACTIVATED
        elif agent_id not in backups:
            found[agent_id] = AGENT_NO_BACKUP
    return found


def _people_gaps(caller_id: str, hidden: dict[str, str]) -> dict[str, list[tuple[str, str | None]]]:
    from src.people.capabilities import may_see

    hidden_ids = set(hidden.values())
    active = {u["id"] for u in users_repo().list_all() if is_person(u) and _is_active(u)} - hidden_ids
    found: dict[str, list[tuple[str, str | None]]] = {}
    described = {
        user_id
        for user_id, row in job_descriptions_repo().all_rows().items()
        if user_id in active and (row.get("responsibilities") or [])
    }
    if described:
        owned: dict[str, list[str]] = {}
        for a in agents_repo().list_for_admin():
            if a.get("deleted_at") is None and not a.get("is_default") and a.get("owner_user_id") in described:
                owned.setdefault(a["owner_user_id"], []).append(a["id"])
        backed = agent_questions_repo().backups_for([i for ids in owned.values() for i in ids])
        for user_id in sorted(described):
            if not any(i in backed for i in owned.get(user_id, [])):
                found.setdefault(user_id, []).append((NO_BACKUP, None))
    holders: dict[str, dict[str, dict[str, Any]]] = {}
    for row in capabilities_repo().active_rows():
        if row.get("holder_kind") == "person" and row.get("topic_id") and row["holder_id"] in active:
            holders.setdefault(row["topic_id"], {}).setdefault(row["holder_id"], row)
    for by_person in holders.values():
        if len(by_person) != 1:
            continue
        ((user_id, row),) = by_person.items()
        if may_see(row, caller_id, visible_agents=set(), hidden=hidden):
            found.setdefault(user_id, []).append((ONLY_HOLDER, row.get("name")))
    return {u: g for u, g in found.items() if not is_hidden({"user_id": u}, hidden)}


def gaps_for(caller_id: str, *, admin: bool, agents_visible: bool = True) -> Gaps:
    hidden = hidden_people()
    return Gaps(
        agents=_agent_gaps(caller_id, admin, set(hidden.values())) if agents_visible else {},
        people=_people_gaps(caller_id, hidden),
    )
