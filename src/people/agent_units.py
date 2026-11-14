from __future__ import annotations

import logging
import uuid
from typing import Any

from src.directory.names import with_directory_names
from src.directory import resolve
from src.directory.units import placed_units
from src.people.place import (
    _MAX_ROUNDS,
    _place_error,
    _places_with_ancestors,
    accountability_for,
    effective_unit,
    nameable_agent_ids,
    person_ref,
)
from src.people.text import fold
from src.repositories import agent_place_repo, agent_units_repo, agents_repo, directory_repo, users_repo

logger = logging.getLogger(__name__)

NAME_MAX = 80


def led_names() -> dict[str, str]:
    return {r["lead_agent_id"]: r["name"] for r in agent_units_repo().all_live()}


def _members(lead_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    leads = set(lead_ids)
    expanded = set(lead_ids)
    parent_of: dict[str, str] = {}
    rows: dict[str, dict[str, Any]] = {}
    frontier = list(lead_ids)
    repo = agent_place_repo()
    for _ in range(_MAX_ROUNDS):
        if not frontier:
            break
        nxt: list[str] = []
        for parent_id, kids in repo.children_of(frontier).items():
            for child in kids:
                if child["id"] in rows:
                    continue
                rows[child["id"]] = child
                parent_of[child["id"]] = parent_id
                if child["id"] not in expanded:
                    expanded.add(child["id"])
                    nxt.append(child["id"])
        frontier = nxt
    out: dict[str, list[dict[str, Any]]] = {lead: [] for lead in lead_ids}
    for agent_id, row in rows.items():
        seen = {agent_id}
        current = parent_of.get(agent_id)
        while current is not None and current not in seen:
            seen.add(current)
            if current in leads:
                out[current].append(row)
            current = parent_of.get(current)
    return out


def unit_records() -> list[dict[str, Any]]:
    rows = agent_units_repo().all_live()
    if not rows:
        return []
    led = {r["lead_agent_id"]: r["name"] for r in rows}
    lead_ids = list(led)
    places = _places_with_ancestors(lead_ids)
    owner_ids = sorted({r["owner_user_id"] for r in rows if r.get("owner_user_id")})
    owners = users_repo().get_info_by_ids(owner_ids) if owner_ids else {}
    owner_attrs = resolve.attributes_for_users(
        [{"id": oid, "email": info.get("email")} for oid, info in owners.items()]
    )
    owner_paths = placed_units(owner_attrs, owner_ids)
    owner_units: dict[str, list[str] | None] = {
        r["lead_agent_id"]: owner_paths.get(r.get("owner_user_id") or "") for r in rows
    }
    members = _members(lead_ids)
    out: list[dict[str, Any]] = []
    for r in rows:
        lead_id = r["lead_agent_id"]
        info = owners.get(r.get("owner_user_id") or "") or {}
        parent_path = effective_unit(lead_id, places, owner_units, led)[0] or []
        under = members.get(lead_id, [])
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "lead": {"id": lead_id, "name": r.get("lead_name") or ""},
                "accountable": person_ref(info.get("email"), r.get("owner_user_id"), info.get("name")),
                "parent_path": list(parent_path),
                "unit_path": [*parent_path, r["name"]],
                "members": [m["id"] for m in under],
                "ready_members": [m["id"] for m in under if m.get("status") == "ready"],
            }
        )
    with_directory_names(record["accountable"] for record in out)
    return out


def _folded(path: list[str]) -> list[str]:
    return [fold(part) for part in path]


def split_by_lead_visibility(
    records: list[dict[str, Any]], caller_id: str, *, admin: bool
) -> tuple[list[dict[str, Any]], list[list[str]]]:
    named = nameable_agent_ids(caller_id, [r["lead"]["id"] for r in records], admin=admin)
    shown = [r for r in records if r["lead"]["id"] in named]
    hidden = [_folded(r["unit_path"]) for r in records if r["lead"]["id"] not in named]
    return shown, hidden


def inside_any(path: list[str] | None, folded_prefixes: list[list[str]]) -> bool:
    if not path or not folded_prefixes:
        return False
    wanted = _folded(path)
    return any(wanted[: len(prefix)] == prefix for prefix in folded_prefixes)


def inside_agent_led_unit(path: list[str]) -> bool:
    wanted = _folded(path)
    return any(wanted[: len(record["unit_path"])] == _folded(record["unit_path"]) for record in unit_records())


def validated_lead(
    agent: dict[str, Any], name: str | None, owner_id: str, parent_path: list[str] | None = None
) -> dict[str, Any]:
    cleaned = (name or "").strip()
    if not cleaned:
        return {"leads_unit": None}
    if agent.get("is_default"):
        raise _place_error(
            "agent_unit_lead_invalid", "lead_default", "The Personal agent cannot lead an agent-led unit."
        )
    if len(cleaned) > NAME_MAX or "/" in cleaned:
        raise _place_error("agent_unit_name_invalid", None, f"A unit name has 1 to {NAME_MAX} characters and no slash.")
    if parent_path is None:
        parent_path = (accountability_for([agent], owner_id, admin=False).get(agent["id"]) or {}).get("unit_path") or []
    if parent_path and fold(parent_path[-1]) == fold(cleaned):
        raise _place_error(
            "agent_unit_name_invalid",
            "same_as_parent_unit",
            "An agent-led unit cannot have the name of the unit it sits in.",
        )
    wanted = _folded([*parent_path, cleaned])
    taken = any(_folded(r["unit_path"]) == wanted for r in unit_records() if r["lead"]["id"] != agent["id"]) or any(
        _folded(path[: len(wanted)]) == wanted for path in directory_repo().unit_paths()
    )
    if taken:
        raise _place_error(
            "agent_unit_name_taken", None, "Another unit with that name already sits in the same unit.", status=409
        )
    return {"leads_unit": cleaned}


def apply_lead(agent: dict[str, Any], name: str | None, owner_id: str) -> None:
    agent_id = str(agent["id"])
    if name:
        agent_units_repo().upsert_for_lead(agent_id, name=name, created_by_user_id=owner_id)
    else:
        agent_units_repo().delete_for_lead(agent_id)


def tell_lead(lead_id: str, member: dict[str, Any], owner_id: str, change_id: str | None) -> None:
    from app.api.agent_settings_changes import _announce
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX, TopicClosed

    unit = agent_units_repo().for_leads([lead_id]).get(lead_id)
    if unit is None or agents_repo().get_by_id(lead_id) is None:
        return
    member_id = str(member["id"])
    owner = users_repo().get_by_id(owner_id) or {}
    repo = agent_conversation_repo()
    content = f"{member.get('name') or 'An agent'} now works in {unit['name']}, under this agent."
    key = change_id or uuid.uuid4().hex
    try:
        main = repo.get_main(str(owner.get("email") or ""), lead_id)
        if main is None:
            return
        with repo.engine.begin() as conn:
            repo.lock_thread_on(conn, main.id)
            post = repo.append_agent_post(
                conn,
                session_id=main.id,
                content=content,
                client_msg_id=f"{AGENT_POST_KEY_PREFIX}agent-unit-member-{key}-{member_id}",
            )
    except (TopicClosed, LookupError):
        logger.info("agent-led unit %s: the lead's conversation is closed or gone", unit["id"])
        return
    if post.created:
        _announce(owner_id, main.id, str(post.message.id))
