from __future__ import annotations

from typing import Any

from src.agent_chat_setup.check_before import check_before_of
from src.directory import resolve
from src.directory.names import with_directory_names
from src.directory.units import placed_units
from src.people.hidden import hidden_people, is_hidden
from src.people.trust import trust_words
from src.repositories import (
    agent_place_repo,
    agent_questions_repo,
    agent_units_repo,
    agents_repo,
    directory_repo,
    users_repo,
)
from src.service_accounts import is_person, is_system_identity
from src.user_identity import normalize_email

_MAX_ROUNDS = 64


def person_ref(email: str | None, user_id: str | None, name: str | None) -> dict[str, Any]:
    return {"email": normalize_email(email), "user_id": user_id, "name": name}


def effective_unit(
    agent_id: str,
    places: dict[str, dict[str, Any]],
    owner_units: dict[str, list[str] | None],
    led: dict[str, str] | None = None,
) -> tuple[list[str] | None, str | None]:
    return _effective_unit(agent_id, places, owner_units, led or {}, frozenset())


def _effective_unit(
    agent_id: str,
    places: dict[str, dict[str, Any]],
    owner_units: dict[str, list[str] | None],
    led: dict[str, str],
    walked: frozenset[str],
) -> tuple[list[str] | None, str | None]:
    own = (places.get(agent_id) or {}).get("unit_path")
    if own:
        return list(own), "agent"
    seen = {agent_id}
    top = agent_id
    current = (places.get(agent_id) or {}).get("parent_agent_id")
    for _ in range(len(places) + 1):
        if not current or current in seen or current not in places:
            break
        seen.add(current)
        top = current
        if current in led and current not in walked:
            above = _effective_unit(current, places, owner_units, led, walked | seen)[0]
            return (above or []) + [led[current]], "agent_led"
        path = places[current].get("unit_path")
        if path:
            return list(path), "parent"
        current = places[current].get("parent_agent_id")
    owner_path = owner_units.get(top) or owner_units.get(agent_id)
    if owner_path:
        return list(owner_path), "owner"
    return None, None


def shown_ref(ref: dict[str, Any] | None, hidden: dict[str, str]) -> dict[str, Any] | None:
    if ref is None or is_hidden(ref, hidden):
        return None
    return ref


def escalation(
    owner: dict[str, Any], backup: dict[str, Any] | None, manager: dict[str, Any] | None
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = [{"role": "owner", "person": owner}]
    if backup is not None:
        steps.append({"role": "backup", "person": backup})
    if manager is not None and normalize_email(manager.get("email")) != normalize_email(owner.get("email")):
        steps.append({"role": "manager", "person": manager})
    return steps


def without_system_agents(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    owner_ids = sorted({str(r["owner_user_id"]) for r in rows if r.get("owner_user_id")})
    if not owner_ids:
        return list(rows)
    owners = users_repo().get_info_by_ids(owner_ids)
    system = {oid for oid, info in owners.items() if is_system_identity(info)}
    return [r for r in rows if r.get("owner_user_id") not in system]


def visible_agent_ids(user_id: str) -> set[str]:
    from app.api.agents_builder_shared import _granted_agent_ids

    repo = agents_repo()
    own = {r["id"]: r for r in repo.list_for_user(user_id)}
    granted = _granted_agent_ids(user_id)
    granted_rows = repo.get_by_ids([a for a in granted if a not in own])
    live = [
        r for r in [*own.values(), *granted_rows.values()] if r.get("deleted_at") is None and not r.get("is_default")
    ]
    return {r["id"] for r in without_system_agents(live)}


def nameable_agent_ids(caller_id: str, agent_ids: list[str], *, admin: bool) -> set[str]:
    wanted = sorted({a for a in agent_ids if a})
    if not wanted:
        return set()
    live = {aid: r for aid, r in agents_repo().get_by_ids(wanted).items() if r.get("deleted_at") is None}
    if admin:
        return set(live)
    shared: set[str] | None = None
    named: set[str] = set()
    for aid, r in live.items():
        if caller_id and r.get("owner_user_id") == caller_id:
            named.add(aid)
            continue
        if r.get("is_default") or r.get("status") != "ready":
            continue
        if shared is None:
            shared = visible_agent_ids(caller_id) if caller_id else set()
        if aid in shared:
            named.add(aid)
    return named


def _places_with_ancestors(agent_ids: list[str]) -> dict[str, dict[str, Any]]:
    repo = agent_place_repo()
    places: dict[str, dict[str, Any]] = dict(repo.places(agent_ids))
    for _ in range(_MAX_ROUNDS):
        missing = sorted(
            {
                p["parent_agent_id"]
                for p in places.values()
                if p.get("parent_agent_id") and p["parent_agent_id"] not in places
            }
        )
        if not missing:
            break
        found = repo.places(missing)
        if not found:
            break
        places.update(found)
    return places


def owner_unit(owner_id: str) -> list[str] | None:
    owner = users_repo().get_info_by_ids([owner_id]).get(owner_id) if owner_id else None
    if not owner:
        return None
    attributes = resolve.attributes_for_users([{"id": owner_id, "email": owner.get("email")}])
    return placed_units(attributes, [owner_id])[owner_id]


def projected_unit(agent: dict[str, Any], parent_agent_id: str | None, unit_path: list[str] | None) -> list[str]:
    from src.people.agent_units import led_names

    agent_id = str(agent["id"])
    places = _places_with_ancestors([agent_id, *([parent_agent_id] if parent_agent_id else [])])
    places[agent_id] = {**(places.get(agent_id) or {}), "parent_agent_id": parent_agent_id, "unit_path": unit_path}
    led = {k: v for k, v in led_names().items() if k != agent_id}
    owner_path = owner_unit(agent.get("owner_user_id") or "")
    return effective_unit(agent_id, places, dict.fromkeys(places, owner_path), led)[0] or []


def _directory_unit_within(path: list[str] | None) -> list[str] | None:
    found = list(path or [])
    repo = directory_repo()
    while found and not repo.unit_path_exists(found):
        found.pop()
    return found or None


def inherited_units_of_children(agent_id: str) -> dict[str, list[str]]:
    from src.people.agent_units import led_names

    children = agent_place_repo().children_of([agent_id]).get(agent_id) or []
    if not children:
        return {}
    places = _places_with_ancestors([c["id"] for c in children])
    led = led_names()
    owner_paths: dict[str, list[str] | None] = {}
    kept: dict[str, list[str]] = {}
    for child in children:
        owner_id = str(child.get("owner_user_id") or "")
        if owner_id not in owner_paths:
            owner_paths[owner_id] = owner_unit(owner_id)
        path, source = effective_unit(child["id"], places, dict.fromkeys(places, owner_paths[owner_id]), led)
        if source == "agent_led":
            path = _directory_unit_within(path)
        elif source != "parent":
            continue
        if path:
            kept[child["id"]] = list(path)
    return kept


def accountability_for(agents: list[dict[str, Any]], caller_id: str, *, admin: bool) -> dict[str, dict[str, Any]]:
    from src.people.agent_units import led_names, unit_records

    rows = [a for a in agents if a.get("id")]
    if not rows:
        return {}
    led = led_names()
    ids = [a["id"] for a in rows]
    places = _places_with_ancestors(ids)
    children = agent_place_repo().children_of(ids)
    backups = agent_questions_repo().backups_for(ids)
    owner_ids = sorted({a["owner_user_id"] for a in rows if a.get("owner_user_id")})
    owners = users_repo().get_info_by_ids(owner_ids) if owner_ids else {}
    owner_attrs = resolve.attributes_for_users(
        [{"id": oid, "email": info.get("email")} for oid, info in owners.items()]
    )
    parent_ids = sorted({p["parent_agent_id"] for aid, p in places.items() if aid in ids and p.get("parent_agent_id")})
    known = {a["id"]: a for a in rows}
    parent_rows = agents_repo().get_by_ids([p for p in parent_ids if p not in known])
    parent_names = {
        **{aid: a.get("name") for aid, a in known.items()},
        **{k: v.get("name") for k, v in parent_rows.items()},
    }
    child_ids = [c["id"] for i in ids for c in children.get(i, [])]
    named = nameable_agent_ids(caller_id, [*parent_ids, *child_ids], admin=admin)
    manager_emails = sorted({e for attrs in owner_attrs.values() if (e := normalize_email(attrs.get("manager_email")))})
    manager_accounts: dict[str, dict[str, Any]] = {}
    for row in users_repo().list_by_emails_ci(manager_emails):
        manager_accounts.setdefault(normalize_email(row.get("email")), row)
    managers: dict[str, dict[str, Any] | None] = {}
    for email in manager_emails:
        account = manager_accounts.get(email)
        gone = account is not None and (account.get("deactivated_at") is not None or account.get("active") is False)
        managers[email] = (
            None
            if gone
            else person_ref(email, account.get("id") if account else None, account.get("name") if account else None)
        )
    hidden = hidden_people()
    owner_paths = placed_units(owner_attrs, owner_ids)
    owner_units: dict[str, list[str] | None] = {}
    for a in rows:
        owner_units[a["id"]] = owner_paths.get(a.get("owner_user_id") or "")
    for a in rows:
        current = (places.get(a["id"]) or {}).get("parent_agent_id")
        for _ in range(len(places) + 1):
            if not current or current in owner_units:
                break
            owner_units[current] = owner_units[a["id"]]
            current = (places.get(current) or {}).get("parent_agent_id")
    leads = {r["lead"]["id"]: r for r in unit_records()} if any(a["id"] in led for a in rows) else {}
    out: dict[str, dict[str, Any]] = {}
    for a in rows:
        aid = a["id"]
        owner_id = a.get("owner_user_id")
        info = owners.get(owner_id or "") or {}
        owner = person_ref(info.get("email"), owner_id, info.get("name"))
        backup_row = backups.get(aid)
        backup = shown_ref(
            person_ref(backup_row.get("email"), backup_row.get("user_id"), backup_row.get("name"))
            if backup_row
            else None,
            hidden,
        )
        manager_email = normalize_email((owner_attrs.get(owner_id or "") or {}).get("manager_email"))
        manager = shown_ref(managers.get(manager_email) if manager_email else None, hidden)
        parent_id = (places.get(aid) or {}).get("parent_agent_id")
        unit_path, unit_source = effective_unit(aid, places, owner_units, led)
        lead_of = leads.get(aid)
        out[aid] = {
            "owner": owner,
            "backup": backup,
            "parent": {"id": parent_id, "name": parent_names.get(parent_id) or ""}
            if parent_id and parent_id in named
            else None,
            "unit_path": unit_path,
            "unit_source": unit_source,
            "escalation": escalation(owner, backup, manager),
            "children": [{"id": c["id"], "name": c["name"]} for c in children.get(aid, []) if c["id"] in named],
            "trust": trust_words(check_before_of(a.get("system_prompt") or ""), a.get("run_review")),
            "leads_unit": {
                "id": lead_of["id"],
                "name": lead_of["name"],
                "unit_path": lead_of["unit_path"],
                "agent_count": len(nameable_agent_ids(caller_id, lead_of["ready_members"], admin=admin)),
            }
            if lead_of
            else None,
        }
    with_directory_names(
        ref for v in out.values() for ref in (v["owner"], v["backup"], *(step["person"] for step in v["escalation"]))
    )
    return out


def _place_error(code: str, reason: str | None, message: str, status: int = 400) -> Exception:
    from fastapi import HTTPException

    detail: dict[str, Any] = {"error": code, "code": code, "message": message}
    if reason is not None:
        detail["reason"] = reason
    return HTTPException(status_code=status, detail=detail)


def _validated_parent(agent: dict[str, Any], parent_id: str, owner_id: str) -> None:
    parent = agents_repo().get_by_id(parent_id)
    if parent is None or parent.get("deleted_at") is not None:
        raise _place_error("agent_parent_invalid", "parent_not_found", "There is no agent with that id.")
    if parent_id == agent["id"]:
        raise _place_error("agent_parent_invalid", "parent_self", "An agent cannot sit under itself.")
    if parent.get("owner_user_id") != owner_id:
        raise _place_error(
            "agent_parent_invalid",
            "parent_other_owner",
            "An agent can only sit under another agent of the same person.",
        )
    if agent["id"] in agent_place_repo().ancestors(parent_id):
        raise _place_error(
            "agent_parent_invalid", "parent_cycle", "That agent already sits under this one, directly or further down."
        )


def _validated_backup(backup_id: str, owner_id: str) -> None:
    user = users_repo().get_by_id(backup_id)
    if user is None:
        raise _place_error("agent_backup_invalid", "backup_not_found", "There is no account with that id.")
    if not is_person(user):
        raise _place_error(
            "agent_backup_invalid", "backup_not_person", "A backup must be a person, not a service account."
        )
    if user.get("deactivated_at") is not None or user.get("active") is False:
        raise _place_error("agent_backup_invalid", "backup_inactive", "That account is deactivated.")
    if backup_id == owner_id:
        raise _place_error("agent_backup_invalid", "backup_is_owner", "The owner cannot be the agent's own backup.")


def resolved_parent(value: str, owner_id: str) -> str:
    found = agents_repo().get_by_id(value)
    if found is not None and found.get("deleted_at") is None:
        return value
    wanted = value.strip().casefold()
    named = [
        a
        for a in agents_repo().list_for_user(owner_id)
        if a.get("deleted_at") is None and str(a.get("name") or "").strip().casefold() == wanted
    ]
    if len(named) == 1:
        return str(named[0]["id"])
    if len(named) > 1:
        raise _place_error(
            "agent_parent_invalid",
            "parent_ambiguous",
            f"{len(named)} of your agents are called {value.strip()!r}; pass the id of the one you mean.",
        )
    raise _place_error("agent_parent_invalid", "parent_not_found", "There is no agent of yours with that id or name.")


def validated_place(agent: dict[str, Any], requested: dict[str, Any], owner_id: str, *, admin: bool) -> dict[str, Any]:
    values: dict[str, Any] = {}
    current_parent = (agent_place_repo().places([agent["id"]]).get(agent["id"]) or {}).get("parent_agent_id")
    parent_after = current_parent
    if "parent_agent_id" in requested:
        parent_id = requested["parent_agent_id"] or None
        if parent_id is not None:
            parent_id = resolved_parent(str(parent_id), owner_id)
            _validated_parent(agent, parent_id, owner_id)
        values["parent_agent_id"] = parent_id
        parent_after = parent_id
        if parent_id is not None:
            values["unit_path"] = None
    if "unit_path" in requested:
        path = [p for p in (requested["unit_path"] or []) if p] or None
        if path is not None:
            if parent_after:
                raise _place_error(
                    "agent_unit_follows_parent", None, "An agent under another agent follows that agent's unit."
                )
            if not directory_repo().unit_path_exists(path):
                from src.people.agent_units import inside_agent_led_unit

                if inside_agent_led_unit(path):
                    raise _place_error(
                        "agent_unit_unknown", None, "An agent joins an agent-led unit by sitting under its lead."
                    )
                raise _place_error("agent_unit_unknown", None, "The directory has no such unit.")
        values["unit_path"] = path
    if "backup_user_id" in requested:
        backup_id = requested["backup_user_id"] or None
        if backup_id is not None:
            _validated_backup(backup_id, owner_id)
        values["backup_user_id"] = backup_id
    moved = "parent_agent_id" in values or "unit_path" in values
    lead_name = requested.get("leads_unit") if "leads_unit" in requested else None
    if moved and "leads_unit" not in requested:
        from src.repositories import agent_units_repo

        lead_name = (agent_units_repo().for_leads([agent["id"]]).get(agent["id"]) or {}).get("name")
    if "leads_unit" in requested or (moved and lead_name):
        from src.people.agent_units import validated_lead

        held = place_settings(str(agent["id"])) if moved else {}
        parent_path = (
            projected_unit(
                agent,
                values.get("parent_agent_id", held.get("parent_agent_id")) or None,
                values.get("unit_path", held.get("unit_path")) or None,
            )
            if moved
            else None
        )
        checked = validated_lead(agent, lead_name, owner_id, parent_path=parent_path)
        if "leads_unit" in requested:
            values.update(checked)
    if (moved or values.get("leads_unit")) and not admin:
        _validated_inside_owner_unit(agent, values, owner_id)
    return values


def _validated_inside_owner_unit(agent: dict[str, Any], values: dict[str, Any], owner_id: str) -> None:
    held = place_settings(str(agent["id"]))
    path = projected_unit(
        agent,
        values.get("parent_agent_id", held.get("parent_agent_id")) or None,
        values.get("unit_path", held.get("unit_path")) or None,
    )
    own = owner_unit(owner_id)
    leads = values["leads_unit"] if "leads_unit" in values else held.get("leads_unit")
    if leads and not own:
        raise _place_error(
            "agent_unit_lead_invalid",
            "owner_without_unit",
            "An agent leads a unit only when the directory places its owner in a unit; an admin can make it lead one.",
        )
    if path and not (own and path[: len(own)] == own):
        raise _place_error(
            "agent_unit_outside_owner_unit",
            None,
            "An agent sits in its owner's unit or a unit below it; only an admin places it elsewhere.",
        )


PLACE_KEYS = ("parent_agent_id", "unit_path", "backup_user_id", "leads_unit")


def place_settings(agent_id: str) -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return dict.fromkeys(PLACE_KEYS)
    place = agent_place_repo().places([agent_id]).get(agent_id) or {}
    backup = agent_questions_repo().backups_for([agent_id]).get(agent_id) or {}
    unit = agent_units_repo().for_leads([agent_id]).get(agent_id) or {}
    return {
        "parent_agent_id": place.get("parent_agent_id"),
        "unit_path": place.get("unit_path"),
        "backup_user_id": backup.get("user_id"),
        "leads_unit": unit.get("name"),
    }


def apply_place(agent: dict[str, Any], values: dict[str, Any], owner_id: str, change_id: str | None = None) -> None:
    from datetime import UTC, datetime

    from src.people import agent_units

    agent_id = str(agent["id"])
    if "parent_agent_id" in values or "unit_path" in values:
        held = place_settings(agent_id)
        merged = {**held, **values}
        placed = agent_place_repo().set_place(
            agent_id,
            parent_agent_id=merged.get("parent_agent_id") or None,
            unit_path=list(merged.get("unit_path") or []) or None,
            owner_id=owner_id,
        )
        if not placed:
            raise _place_error(
                "agent_parent_invalid",
                "parent_cycle",
                "That agent already sits under this one, directly or further down.",
            )
        new_parent = merged.get("parent_agent_id") or None
        if new_parent and new_parent != held.get("parent_agent_id"):
            agent_units.tell_lead(new_parent, agent, owner_id, change_id)
    if "leads_unit" in values:
        agent_units.apply_lead(agent, values["leads_unit"], owner_id)
    if "backup_user_id" in values:
        agent_questions_repo().set_backup(
            agent_id, values["backup_user_id"] or None, added_by_user_id=owner_id, now=datetime.now(UTC)
        )
