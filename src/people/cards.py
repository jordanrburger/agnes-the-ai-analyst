from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from src.directory.names import with_directory_names
from src.people import place
from src.people.also_owns import also_owns
from src.people.groups import person_groups, viewer_of
from src.people.hidden import hidden_people, is_hidden
from src.people.search import agent_status
from src.people.status import DEACTIVATED
from src.people.switch import help_counts_shown, people_enabled
from src.repositories import (
    agent_questions_repo,
    agents_repo,
    directory_repo,
    help_records_repo,
    job_descriptions_repo,
    users_repo,
)
from src.user_identity import normalize_email

HELPED_WINDOW = timedelta(days=90)


def person_ref(email: str | None, account: dict[str, Any] | None) -> dict[str, Any]:
    return place.person_ref(email, account.get("id") if account else None, account.get("name") if account else None)


def _owned(owner_id: str) -> list[dict[str, Any]]:
    return place.without_system_agents(
        [a for a in agents_repo().list_for_user(owner_id) if a.get("deleted_at") is None and not a.get("is_default")]
    )


def _created(agent: dict[str, Any]) -> tuple[bool, str, str]:
    created = agent.get("created_at")
    return (created is None, str(created or ""), agent["id"])


def person_agents(
    owner_id: str, caller_id: str, *, admin: bool, visible_agents: set[str] | None = None
) -> tuple[list[dict[str, Any]], int]:
    from app.resource_types import ResourceType
    from app.services.agent_activity import run_states_for_owner
    from app.services.library_sharing import share_group_ids_by_resource

    owned = _owned(owner_id)
    mine = owner_id == caller_id
    if mine:
        shown = owned if visible_agents is None else [a for a in owned if a["id"] in visible_agents]
        private = len(owned) - len(shown)
    else:
        ready = [a for a in owned if agent_status(a) == "ready"]
        if admin:
            visible = {a["id"] for a in ready}
        else:
            visible = place.visible_agent_ids(caller_id) if visible_agents is None else visible_agents
        shown = [a for a in ready if a["id"] in visible]
        private = len(ready) - len(shown)
    if not shown:
        return [], private
    places = place.accountability_for(shown, caller_id, admin=admin)
    shares = share_group_ids_by_resource(ResourceType.AGENT.value)
    attention = run_states_for_owner(owner_id).attention
    out: list[dict[str, Any]] = []
    for a in sorted(shown, key=lambda a: ((a.get("name") or "").casefold(), a["id"])):
        where = places.get(a["id"]) or {}
        out.append(
            {
                "id": a["id"],
                "name": a.get("name") or "",
                "description": a.get("description"),
                "role": a.get("role"),
                "status": agent_status(a),
                "trust": where.get("trust"),
                "under": (where.get("parent") or {}).get("id"),
                "unit_path": where.get("unit_path"),
                "shared_group_count": len(shares.get(a["id"]) or ()),
                "mine": mine,
                "needs": ("you" if mine else "owner") if a["id"] in attention else None,
            }
        )
    return out, private


def _backup(owner_id: str) -> dict[str, Any] | None:
    owned = sorted(_owned(owner_id), key=_created)
    backups = agent_questions_repo().backups_for([a["id"] for a in owned])
    if not backups:
        return None
    counts = Counter(b["user_id"] for b in backups.values())
    first_seen: dict[str, int] = {}
    for index, a in enumerate(owned):
        found = backups.get(a["id"])
        if found:
            first_seen.setdefault(found["user_id"], index)
    winner = min(counts, key=lambda uid: (-counts[uid], first_seen.get(uid, len(owned))))
    row = next(b for b in backups.values() if b["user_id"] == winner)
    return place.person_ref(row.get("email"), row.get("user_id"), row.get("name"))


COLLEAGUES_MAX = 20


def colleagues_of(card: dict[str, Any], hidden: dict[str, str]) -> list[dict[str, Any]]:
    manager = card.get("manager")
    own = normalize_email(card.get("email"))
    if not manager or not manager.get("email") or not own:
        return []
    peers = [
        r for r in directory_repo().reports_of(normalize_email(manager["email"])) if normalize_email(r["email"]) != own
    ]
    peers = [r for r in peers if not is_hidden({"email": r["email"]}, hidden)]
    accounts = {normalize_email(a.get("email")): a for a in users_repo().list_by_emails_ci([r["email"] for r in peers])}
    out: list[dict[str, Any]] = []
    for r in peers:
        account = accounts.get(normalize_email(r["email"]))
        if account is not None and (account.get("deactivated_at") is not None or account.get("active") is False):
            continue
        if account is not None and is_hidden({"email": r["email"], "user_id": account.get("id")}, hidden):
            continue
        ref = {
            "email": normalize_email(r["email"]),
            "user_id": account.get("id") if account else None,
            "name": (account or {}).get("name") or r.get("name"),
            "title": r.get("title"),
        }
        out.append(ref)
        if len(out) == COLLEAGUES_MAX:
            break
    return out


def _ask_agent(owner_id: str, caller_id: str, visible_agents: set[str] | None) -> dict[str, Any] | None:
    from app.api.agents_builder_shared import _granted_agent_ids

    if owner_id == caller_id or not caller_id:
        return None
    granted = _granted_agent_ids(caller_id)
    if visible_agents is not None:
        granted &= visible_agents
    for a in sorted(_owned(owner_id), key=_created):
        if agent_status(a) == "ready" and a["id"] in granted:
            return {"id": a["id"], "name": a.get("name") or ""}
    return None


def enrich(
    card: dict[str, Any],
    user: dict[str, Any],
    *,
    admin: bool,
    visible_agents: set[str] | None = None,
    subject: Any = None,
) -> dict[str, Any]:
    caller_id = str(user.get("id") or "")
    caller_email = normalize_email(user.get("email"))
    owner_id = card.get("user_id")
    card["is_self"] = bool(owner_id and owner_id == caller_id) or (
        bool(caller_email) and normalize_email(card.get("email")) == caller_email
    )
    card["colleagues"] = colleagues_of(card, hidden_people())
    if not owner_id:
        return card
    description = job_descriptions_repo().get(owner_id) or {}
    card["job_description"] = description.get("text") or None
    card["job_description_updated_at"] = description.get("updated_at")
    card["responsibilities"] = (
        [] if card.get("status") == DEACTIVATED else list(description.get("responsibilities") or [])
    )
    card["agents"], private = person_agents(owner_id, caller_id, admin=admin, visible_agents=visible_agents)
    card["private_agent_count"] = private if owner_id == caller_id or admin else None
    card["helped_count"] = (
        None
        if description.get("help_counts_hidden") or not help_counts_shown()
        else help_records_repo().helped_counts([owner_id], datetime.now(UTC) - HELPED_WINDOW).get(owner_id, 0)
    )
    hidden = hidden_people()
    backup = place.shown_ref(_backup(owner_id), hidden)
    card["backup"] = backup
    owner = place.person_ref(card.get("email"), owner_id, card.get("name"))
    manager_card = card.get("manager")
    manager = place.shown_ref(
        place.person_ref(manager_card.get("email"), manager_card.get("user_id"), manager_card.get("name"))
        if manager_card
        else None,
        hidden,
    )
    card["escalation"] = [s for s in place.escalation(owner, backup, manager) if s["role"] != "owner"]
    with_directory_names([backup, *(step["person"] for step in card["escalation"])])
    card["also_owns"] = also_owns(owner_id, user if subject is None else subject)
    card["ask_agent"] = _ask_agent(owner_id, caller_id, visible_agents)
    card["groups"] = person_groups(card, viewer_of(user if subject is None else subject))
    if people_enabled():
        from src.people.capabilities import for_person_card

        card["capabilities"] = for_person_card(owner_id, caller_id)
    return card
